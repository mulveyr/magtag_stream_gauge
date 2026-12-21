"""Portable USGS CSV parsing, fixed-memory graph aggregation and time helpers."""
import time
import math

API = "https://api.waterdata.usgs.gov/ogcapi/v1/collections/continuous/items"
LATEST_API = "https://api.waterdata.usgs.gov/ogcapi/v1/collections/latest-continuous/items"
HOURS = (1, 12, 24, 168)
RANGE_NAMES = ("1h", "12h", "1d", "1w")
LIMIT = 50000
PROPERTIES = "time,value,time_series_id,approval_status"
PARAMETERS = ("00060", "00065")

class CombinedUnsupported(RuntimeError):
    """The server cannot provide a usable two-parameter response."""

class RowLimitError(ValueError):
    """A full page may omit data, so avoid plotting it as complete."""

def iso(epoch):
    """Format an API boundary. The device RTC stays on UTC year-round."""
    t = time.localtime(epoch)
    return "%04d-%02d-%02dT%02d:%02d:%02dZ" % t[:6]

def site_id(site):
    if site.startswith("USGS-"):
        site = site[5:]
    if not site or not site.isdigit():
        raise ValueError("USGS_SITE must be a numeric USGS site ID")
    return "USGS-" + site

def make_url(site, parameter, start, end):
    return (API + "?monitoring_location_id=" + site_id(site) +
            "&parameter_code=" + parameter +
            "&datetime=" + iso(start) + "%2F" + iso(end) +
            "&f=csv&skipGeometry=true&limit=" + str(LIMIT) +
            "&properties=" + PROPERTIES +
            (",parameter_code" if "," in parameter else ""))

def csv_fields(line):
    # Most USGS CSV records are unquoted: split in native code rather than
    # walking every character in Python on the ESP32-S2.
    if '"' not in line:
        return line.split(",")
    # Quoted fallback, including escaped quotes and commas within fields.
    out, field = [], []
    quoted = False
    i = 0
    while i < len(line):
        c = line[i]
        if c == '"':
            if quoted and i + 1 < len(line) and line[i+1] == '"':
                field.append('"')
                i += 1
            else:
                quoted = not quoted
        elif c == "," and not quoted:
            out.append("".join(field))
            field = []
        else:
            field.append(c)
        i += 1
    if quoted:
        raise ValueError("Incomplete CSV record")
    out.append("".join(field))
    return out

def lines(chunks):
    """Reassemble records across HTTP chunks, decoding only complete lines."""
    pending = b""
    for chunk in chunks:
        if not chunk:
            continue
        parts = (pending + chunk).split(b"\n")
        pending = parts.pop()
        if len(pending) > 16384:
            raise ValueError("Unexpectedly long CSV line")
        for part in parts:
            if part.strip():
                yield part.rstrip(b"\r").decode()
    if pending.strip():
        yield pending.rstrip(b"\r").decode()

class Graph:
    """Keep extrema and first/last observation for each screen column."""
    def __init__(self, start, end, columns=107):
        self.start, self.end, self.columns = start, end, columns
        self.bins = [None] * columns
        self.latest = None
        self.latest_time = None
        self.minimum = None
        self.maximum = None
        self.count = 0
        self.series = None
        self.provisional = False

    def add(self, timestamp, value, provisional=False):
        if timestamp < self.start or timestamp > self.end:
            return
        if not math.isfinite(value) or value <= -999999:
            return
        # Map elapsed time onto [0, columns - 1]. The right edge includes
        # the end timestamp. A latest-only request collapses to column zero.
        i = min(self.columns-1, int((timestamp-self.start) *
                (self.columns-1) / (self.end-self.start)))
        b = self.bins[i]
        if b is None:
            # min, max, first time/value, last time/value
            self.bins[i] = [value, value, timestamp, value, timestamp, value]
        else:
            b[0], b[1] = min(b[0], value), max(b[1], value)
            # CSV order can differ from time order. Compare timestamps so
            # the renderer connects the chronological edges of each bin.
            if timestamp < b[2]:
                b[2], b[3] = timestamp, value
            if timestamp >= b[4]:
                b[4], b[5] = timestamp, value
        if self.latest_time is None or timestamp >= self.latest_time:
            self.latest_time, self.latest = timestamp, value
            self.provisional = provisional
        self.minimum = value if self.minimum is None else min(self.minimum, value)
        self.maximum = value if self.maximum is None else max(self.maximum, value)
        self.count += 1

def parse_utc_cached(value, day_cache):
    if len(value) < 19:
        raise ValueError("Invalid observation time")
    day = value[:10]
    if day_cache[0] != day:
        # CSV timestamps are UTC. Only recompute the midnight epoch when
        # the date changes, then add the time of day with integer arithmetic.
        midnight = time.mktime((int(value[:4]), int(value[5:7]), int(value[8:10]),
                                0, 0, 0, 0, 0, -1))
        day_cache[0], day_cache[1] = day, midnight
    return (day_cache[1] + 3600*int(value[11:13]) +
            60*int(value[14:16]) + int(value[17:19]))

def parse_csv_series(chunks, start, end, columns=107, parameters=None):
    """Stream one Graph or a list in requested parameter order.

    Keep only the current row, a date conversion cache and the graph bins.
    Bad samples can be skipped individually. A missing routing column or
    a potentially truncated page invalidates the combined result.
    """
    rows = iter(lines(chunks))
    # CircuitPython builds may provide next(iterator) only.
    try:
        header_line = next(rows)
    except StopIteration:
        # USGS sends HTTP 200 with a zero-byte CSV if the requested window
        # has no observations (e.g. delayed telemetry in the last hour).
        # Preserve the two graph slots and let the display show No readings.
        if parameters is None:
            return Graph(start, end, columns)
        return [Graph(start, end, columns) for _ in parameters]
    if header_line.startswith("\ufeff"):
        header_line = header_line[1:]
    header = csv_fields(header_line)
    # Use column names, not a hard-coded USGS CSV column position.
    ix_t, ix_v = header.index("time"), header.index("value")
    ix_s = header.index("time_series_id") if "time_series_id" in header else None
    ix_p = header.index("approval_status") if "approval_status" in header else None
    if parameters is not None and "parameter_code" not in header:
        raise CombinedUnsupported("Missing parameter_code in USGS combined CSV")
    ix_param = header.index("parameter_code") if parameters is not None else None
    graphs = {p: Graph(start, end, columns) for p in parameters} if parameters is not None else None
    graph = Graph(start, end, columns) if parameters is None else None
    day_cache = [None, 0]
    row_count = 0
    for line in rows:
        row_count += 1
        try:
            row = csv_fields(line)
            if graphs is not None:
                graph = graphs.get(row[ix_param])
                if graph is None:
                    continue
            val = float(row[ix_v])
            if not math.isfinite(val) or val <= -999999:
                continue
            stamp = parse_utc_cached(row[ix_t], day_cache)
            # Avoid mixing distinct sensor series at a configurable gauge.
            series = row[ix_s] if ix_s is not None else ""
            if graph.series is None:
                graph.series = series
            if series != graph.series:
                continue
            graph.add(stamp, val, ix_p is not None and
                      row[ix_p].lower() == "provisional")
        except (ValueError, IndexError, OverflowError):
            continue
    if row_count >= LIMIT:
        raise RowLimitError("USGS row limit reached; data may be incomplete")
    return [graphs[p] for p in parameters] if graphs is not None else graph

def parse_csv(chunks, start, end, columns=107):
    return parse_csv_series(chunks, start, end, columns)

def parse_combined(chunks, start, end, columns=107):
    return parse_csv_series(chunks, start, end, columns, PARAMETERS)

def fetch(session, site, parameter, start, end, api_key, timeout):
    headers = {"Accept": "text/csv", "Accept-Encoding": "identity"}
    if api_key:
        headers["X-Api-Key"] = api_key
    url = make_url(site, parameter, start, end)
    with session.get(url, headers=headers, stream=True, timeout=timeout) as response:
        if response.status_code != 200:
            raise RuntimeError("USGS HTTP %d" % response.status_code)
        return parse_csv(response.iter_content(chunk_size=4096), start, end)

def fetch_both(session, site, start, end, api_key, timeout):
    headers = {"Accept": "text/csv", "Accept-Encoding": "identity"}
    if api_key:
        headers["X-Api-Key"] = api_key
    url = make_url(site, ",".join(PARAMETERS), start, end)
    with session.get(url, headers=headers, stream=True, timeout=timeout) as response:
        if response.status_code in (400, 422):
            raise CombinedUnsupported("USGS HTTP %d" % response.status_code)
        if response.status_code != 200:
            raise RuntimeError("USGS HTTP %d" % response.status_code)
        return parse_combined(response.iter_content(chunk_size=4096), start, end)

def make_latest_url(site):
    return (LATEST_API + "?monitoring_location_id=" + site_id(site) +
            "&parameter_code=" + ",".join(PARAMETERS) +
            "&f=csv&skipGeometry=true&limit=" + str(LIMIT) +
            "&properties=" + PROPERTIES + ",parameter_code")

def fetch_latest_both(session, site, now, api_key, timeout):
    headers = {"Accept": "text/csv", "Accept-Encoding": "identity"}
    if api_key:
        headers["X-Api-Key"] = api_key
    with session.get(make_latest_url(site), headers=headers, stream=True,
                     timeout=timeout) as response:
        if response.status_code != 200:
            raise RuntimeError("USGS latest HTTP %d" % response.status_code)
        # A single bin per parameter suffices: only the timestamp is used.
        return parse_combined(response.iter_content(chunk_size=4096),
                              0, now, columns=1)

def available_window_end(latest_graphs, now, duration):
    """Return an older anchor, now for a fresh retry, or None for no data."""
    current_start = now-duration
    times = [g.latest_time for g in latest_graphs
             if g is not None and g.latest_time is not None and
             0 < g.latest_time <= now]
    if not times:
        return None
    newest = max(times)
    # If observations arrived after the original query, request the latest
    # normal window once more, instead of labeling current data historical.
    return min(now, newest if newest < current_start else now)

def scale(graph):
    """Pad constant readings so the plot has a nonzero vertical range."""
    lo, hi = graph.minimum, graph.maximum
    if lo == hi:
        pad = max(abs(lo)*0.03, 0.01)
        return lo-pad, hi+pad
    return lo, hi
