"""USGS stream monitor for the original Adafruit MagTag / CircuitPython 11."""
import os
import time
import gc
import ssl
import rtc
import alarm
import analogio
import board
import digitalio
import displayio
import terminalio
import wifi
import socketpool
import adafruit_requests
import adafruit_ntp
from adafruit_display_text import label

from gauge import (HOURS, RANGE_NAMES, fetch, fetch_both, scale,
                   fetch_latest_both, available_window_end,
                   CombinedUnsupported, RowLimitError)

PINS = (board.BUTTON_A, board.BUTTON_B, board.BUTTON_C, board.BUTTON_D)
DISPLAY = board.DISPLAY
MAGIC = 0xA7

def log_exception(exc):
    # Load traceback only on error. Keep this path safe even if the
    # diagnostic itself fails so the board can still go back to sleep.
    try:
        import traceback
        traceback.print_exception(exc)
    except Exception:
        print("Traceback unavailable:", repr(exc))

def setting(key, default):
    value = os.getenv(key)
    return default if value is None else value

# Clamp numeric settings once at startup. All scheduling below uses seconds
# except local clock boundaries, which are minutes since midnight.
def number(key, default, minimum, maximum):
    try:
        return max(minimum, min(maximum, int(setting(key, default))))
    except (ValueError, TypeError):
        return default

def parse_clock(value):
    """Return minutes past local midnight; reject malformed HH:MM values."""
    parts = str(value).split(":")
    if len(parts) != 2 or len(parts[0]) != 2 or len(parts[1]) != 2:
        raise ValueError("Expected HH:MM")
    hour, minute = int(parts[0]), int(parts[1])
    if not 0 <= hour < 24 or not 0 <= minute < 60:
        raise ValueError("Invalid clock time")
    return hour*60+minute

def clock_setting(key, default):
    try:
        return parse_clock(setting(key, default))
    except (ValueError, TypeError):
        print("Invalid", key, "- using", default)
        return parse_clock(default)

SITE = str(setting("USGS_SITE", "04232050"))
NAME = str(setting("USGS_NAME", "Allen Creek"))
TIMEZONE = str(setting("USGS_TIMEZONE", "US/Eastern"))
INTERVAL = number("UPDATE_MINUTES", 15, 1, 1440) * 60
RETRY = number("ERROR_RETRY_MINUTES", 15, 1, 1440) * 60
NIGHT_START = clock_setting("USGS_NIGHT_START", "23:00")
NIGHT_END = clock_setting("USGS_NIGHT_END", "08:00")
NIGHT_INTERVAL = number("USGS_NIGHT_REFRESH_SECONDS", 1800, 60, 86400)
SCHEDULE_MAGIC = 0xC3
HTTP_TIMEOUT = number("HTTP_TIMEOUT_SECONDS", 25, 5, 120)
WIFI_TIMEOUT = number("WIFI_TIMEOUT_SECONDS", 20, 5, 120)
GAP = number("MAX_GAP_MINUTES", 72, 1, 10080) * 60
MODE = str(setting("SLEEP_MODE", "deep")).lower()
UPDATE_SCREEN = str(setting("UPDATE_SCREEN", "button")).lower()
UPDATE_LED = number("UPDATE_LED", 1, 0, 1)
LOW_BATTERY_MV = number("LOW_BATTERY_MV", 3600, 2500, 4500)
LOW_BATTERY_REFRESH_MINUTES = number("LOW_BATTERY_REFRESH_MINUTES", 60, 0, 1440)
LONG_RANGE_NAMES = ("Last hour", "Last 12 hours", "Last 24 hours", "Last 7 days")
default_hours = number("DEFAULT_RANGE_HOURS", 24, 1, 168)
DEFAULT = HOURS.index(default_hours) if default_hours in HOURS else 2

# The button, range, duration and graph labels share a zero-based index.
# Only a pin alarm changes it. Timer wakes restore bytes 0 and 1.
def select_range(wake, fallback):
    if isinstance(wake, alarm.pin.PinAlarm):
        for i, pin in enumerate(PINS):
            if wake.pin == pin:
                return i
    return fallback

def remembered():
    if alarm.sleep_memory[0] == MAGIC and alarm.sleep_memory[1] < 4:
        return alarm.sleep_memory[1]
    return DEFAULT

def remember(index):
    alarm.sleep_memory[0] = MAGIC
    alarm.sleep_memory[1] = index

def disable_peripherals():
    # Original MagTag: NeoPixel/light-sensor supply active low; speaker active high.
    for name, state in (("NEOPIXEL_POWER", True), ("SPEAKER_ENABLE", False)):
        pin = getattr(board, name, None)
        if pin is not None:
            try:
                io = digitalio.DigitalInOut(pin)
                io.switch_to_output(value=state)
                io.deinit()  # high impedance default also disables these circuits
            except (ValueError, RuntimeError):
                pass

def read_battery():
    """Average eight ADC samples and undo the 2:1 divider to estimate volts."""
    try:
        # Sample when Wi-Fi is off to avoid radio-related voltage fluctuations.
        with analogio.AnalogIn(board.BATTERY) as adc:
            total = 0
            for _ in range(8):
                total += adc.value
                time.sleep(0.02)
        voltage = total / 8 / 65535 * 3.3 * 2
        if 2.5 <= voltage <= 4.5:
            return voltage
    except (ValueError, OSError, AttributeError, RuntimeError) as exc:
        print("Battery reading unavailable:", repr(exc))
    return None

def is_low_battery(voltage):
    return voltage is not None and int(voltage*1000 + 0.5) <= LOW_BATTERY_MV

def add_text(group, text, x, y, size=1, black=True):
    obj = label.Label(terminalio.FONT, text=str(text), scale=size,
                      color=0x000000 if black else 0xFFFFFF,
                      anchor_point=(0, 0), anchored_position=(x, y))
    group.append(obj)

def line(bitmap, x0, y0, x1, y1, color=1):
    # Bresenham line drawing accumulates integer error between pixels.
    # Each step advances x, y or both, so steep spikes stay connected.
    dx, dy = abs(x1-x0), -abs(y1-y0)
    sx, sy = (1 if x0<x1 else -1), (1 if y0<y1 else -1)
    err = dx+dy
    while True:
        bitmap[x0, y0] = color
        if x0 == x1 and y0 == y1:
            break
        e = 2*err
        if e >= dy:
            err += dy
            x0 += sx
        if e <= dx:
            err += dx
            y0 += sy

def draw_header(group, bitmap, voltage):
    # Header shares one 14-pixel row; warning never covers either graph,
    # observation time or button labels.
    low = is_low_battery(voltage)
    if low:
        right = "RECHARGE BATTERY %.2f V" % voltage
        for y in range(14):
            line(bitmap, 0, y, 295, y)
    elif voltage is None:
        right = "Battery --"
    else:
        right = "Battery %.2f V" % voltage
    right_x = 296 - 3 - 6*len(right)
    left = NAME + " " + (SITE[5:] if SITE.startswith("USGS-") else SITE)
    # Clip the site text rather than allow it to overlap the battery label.
    left = left[:max(0,(right_x-7)//6)]
    add_text(group, left, 3, 0, black=not low)
    add_text(group, right, right_x, 0, black=not low)

def fmt(value):
    if value is None:
        return "--"
    if abs(value) >= 10000:
        return "%.1fk" % (value/1000)
    if abs(value) >= 100:
        return "%.0f" % value
    if abs(value) >= 10:
        return "%.1f" % value
    return "%.2f" % value

def graph_plot(group, bmp, graph, left, title, unit, problem):
    add_text(group, title, left+3, 17)
    if graph is None or graph.latest is None:
        add_text(group, "-- " + unit, left+3, 27, 2)
        add_text(group, (problem or "No readings")[:22], left+3, 66)
        return
    add_text(group, fmt(graph.latest), left+3, 27, 2)
    add_text(group, unit, left+100, 34)
    lo, hi = scale(graph)
    # Graph is 107 pixel columns plus labels. Separate scales for each parameter.
    x0, y0, y1 = left+37, 54, 99
    line(bmp, x0-1, y0, x0-1, y1)
    line(bmp, x0-1, y1, x0+106, y1)
    add_text(group, fmt(hi), left+1, y0-3)
    add_text(group, fmt(lo), left+1, y1-10)
    # Pixel rows increase downward. Map the lowest value to the bottom.
    def pos(val):
        return max(y0, min(y1, y1-int((val-lo)/(hi-lo)*(y1-y0)+0.5)))
    # Each bin stores low, high, first time/value and last time/value.
    # Join the previous exit to this entry only across short gaps. Draw the
    # entire vertical span too, preserving peaks hidden between endpoints.
    # prev holds (last timestamp, x pixel, last value).
    prev = None
    for i, b in enumerate(graph.bins):
        if b is None:
            continue
        x = x0+i
        if prev is not None and b[2]-prev[0] <= GAP:
            line(bmp, prev[1], pos(prev[2]), x, pos(b[3]))
        line(bmp, x, pos(b[0]), x, pos(b[1]))
        prev = (b[4], x, b[5])

def wait_for_display():
    # Do not replace the previous root group while its refresh is in progress.
    while DISPLAY.busy:
        time.sleep(0.1)
    wait = DISPLAY.time_to_refresh
    if wait > 0:
        time.sleep(wait + 0.1)

def refresh_group(root, wait_until_finished):
    wait_for_display()
    DISPLAY.root_group = root
    DISPLAY.refresh()
    if wait_until_finished:
        while DISPLAY.busy:
            time.sleep(0.1)

def show_updating(index, battery=None):
    root = displayio.Group()
    # A solid white background is sufficient for the short status screen.
    bitmap = displayio.Bitmap(296, 128, 2)
    palette = displayio.Palette(2)
    palette[0], palette[1] = 0xFFFFFF, 0x000000
    root.append(displayio.TileGrid(bitmap, pixel_shader=palette))
    draw_header(root, bitmap, battery)
    msg = "Updating..."
    add_text(root, msg, (296 - len(msg)*12)//2, 39, 2)
    msg = LONG_RANGE_NAMES[index]
    add_text(root, msg, (296 - len(msg)*6)//2, 70)
    msg = "Retrieving USGS data"
    add_text(root, msg, (296 - len(msg)*6)//2, 92)
    # Start the e-paper refresh, but don't wait for the whole waveform.
    # The network fetch can run while the status image is being drawn.
    refresh_group(root, False)

def start_indicator():
    if not UPDATE_LED:
        return None
    try:
        led = digitalio.DigitalInOut(board.LED)
        led.switch_to_output(value=True)
        return led
    except (AttributeError, ValueError, RuntimeError):
        return None

def stop_indicator(led):
    if led is not None:
        try:
            led.value = False
        finally:
            led.deinit()

def timezone_spec():
    # standard UTC offset, standard label, daylight label (None = fixed)
    zones = {
        "US/Eastern": (-5, "EST", "EDT"),
        "America/New_York": (-5, "EST", "EDT"),
        "US/Central": (-6, "CST", "CDT"),
        "America/Chicago": (-6, "CST", "CDT"),
        "US/Mountain": (-7, "MST", "MDT"),
        "America/Denver": (-7, "MST", "MDT"),
        "US/Pacific": (-8, "PST", "PDT"),
        "America/Los_Angeles": (-8, "PST", "PDT"),
        "America/Phoenix": (-7, "MST", None),
        "US/Alaska": (-9, "AKST", "AKDT"),
        "America/Anchorage": (-9, "AKST", "AKDT"),
        "US/Hawaii": (-10, "HST", None),
        "Pacific/Honolulu": (-10, "HST", None),
        "UTC": (0, "UTC", None),
    }
    return zones.get(TIMEZONE, zones["US/Eastern"])

def timezone_info(epoch):
    """UTC offset in hours and zone abbreviation for an observation."""
    offset, standard, daylight = timezone_spec()
    zone = standard
    if daylight is not None:
        # The RTC and time.mktime convention are intentionally UTC.
        year = time.localtime(epoch).tm_year
        march = time.mktime((year, 3, 1, 0, 0, 0, 0, 0, -1))
        november = time.mktime((year, 11, 1, 0, 0, 0, 0, 0, -1))
        # Second Sunday in March at 02:00 standard local time;
        # first Sunday in November at 02:00 daylight local time.
        start = march + (((6-time.localtime(march).tm_wday)%7)+7)*86400 + (2-offset)*3600
        end = november + ((6-time.localtime(november).tm_wday)%7)*86400 + (1-offset)*3600
        if start <= epoch < end:
            offset += 1
            zone = daylight
    return offset, zone

def local_timestamp(epoch):
    """Format in local time without changing the internal UTC clock."""
    offset, zone = timezone_info(epoch)
    t = time.localtime(epoch + offset*3600)
    return "%02d-%02d %d:%02d %s %s" % (
        t.tm_mon, t.tm_mday, t.tm_hour%12 or 12, t.tm_min,
        "AM" if t.tm_hour < 12 else "PM", zone)

def in_night(minute, start, end):
    if start == end:
        return False
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end

def seconds_until(epoch, boundary):
    """Seconds to next local schedule boundary, accounting for US DST."""
    offset, _ = timezone_info(epoch)
    local = time.localtime(epoch + offset*3600)
    elapsed = local.tm_hour*3600 + local.tm_min*60 + local.tm_sec
    wall = epoch + offset*3600 - elapsed + boundary*60
    if boundary*60 <= elapsed:
        wall += 86400
    standard, _, daylight = timezone_spec()
    # Convert the target wall time with both candidate offsets. Only keep
    # candidates whose actual zone agrees, then take the first future one.
    possible = []
    for off in ((standard, standard+1) if daylight is not None else (standard,)):
        utc = wall - off*3600
        if utc > epoch and timezone_info(utc)[0] == off:
            possible.append(utc-epoch)
    return min(possible) if possible else None

def choose_delay(epoch, low=False, failed=False, night_hint=False):
    """Return (sleep seconds, currently night) for the completed update."""
    if epoch is not None:
        offset, _ = timezone_info(epoch)
        local = time.localtime(epoch + offset*3600)
        night = in_night(local.tm_hour*60+local.tm_min, NIGHT_START, NIGHT_END)
    else:
        night = bool(night_hint) and NIGHT_START != NIGHT_END
    low_minimum = LOW_BATTERY_REFRESH_MINUTES*60 if low else 0
    def duration(is_night):
        base = RETRY if failed else INTERVAL
        if is_night:
            base = max(base, INTERVAL, NIGHT_INTERVAL)
        return max(60, base, low_minimum)
    delay = duration(night)
    # Resume the daytime cadence near the end of night, and enter night
    # near its start. Low-battery minimums take precedence.
    if epoch is not None and NIGHT_START != NIGHT_END and not low_minimum:
        if duration(not night) != delay:
            remaining = seconds_until(epoch, NIGHT_END if night else NIGHT_START)
            if remaining is not None:
                delay = min(delay, max(60, remaining))
    return int(delay), night

def remembered_schedule():
    # Bytes 0 and 1 are reserved for the selected graph range.
    try:
        mem = alarm.sleep_memory
        if mem[2] != SCHEDULE_MAGIC:
            return None, False
        epoch = (mem[3]<<24) | (mem[4]<<16) | (mem[5]<<8) | mem[6]
        return (epoch if 1577836800 <= epoch <= 2147483647 else None), bool(mem[7])
    except (IndexError, ValueError, TypeError):
        return None, False

def remember_schedule(epoch, seconds, night):
    try:
        mem = alarm.sleep_memory
        # Invalidate first. Commit the marker only after writing the planned
        # UTC wake time (bytes 3–6, big endian) and night flag (byte 7).
        mem[2] = 0
        next_epoch = int(epoch+seconds) if epoch is not None else 0
        if next_epoch < 1577836800 or next_epoch > 2147483647:
            next_epoch = 0
        for i in range(4):
            mem[3+i] = (next_epoch >> (24-8*i)) & 255
        mem[7] = int(night)
        mem[2] = SCHEDULE_MAGIC
    except (IndexError, ValueError, TypeError):
        pass

def schedule_clock(now, started, wake):
    """Prefer synchronized RTC; then retained timer estimate, then hint."""
    estimate, hint = remembered_schedule()
    elapsed = int(time.monotonic()-started)
    if now is not None:
        # NTP set RTC in this update; actual current time includes fetch/render.
        return int(time.time()), hint
    try:
        actual = int(time.time())
        if 1577836800 <= actual <= 2147483647:
            return actual, hint
    except (ValueError, OverflowError):
        pass
    if estimate is not None and isinstance(wake, alarm.time.TimeAlarm):
        return estimate+elapsed, hint
    # On an unsynchronized manual wake, the planned timer epoch is not
    # a trustworthy current time. Keep the prior night/day mode only.
    return None, hint if wake is not None else False

def observation_age(now, observed):
    minutes = max(0, int((now-observed)//60))
    if minutes >= 1440:
        return "%dd %dh ago" % (minutes//1440, (minutes%1440)//60)
    return "%dm ago" % minutes

def render(index, graphs, errors, now, battery=None, available=False):
    root = displayio.Group()
    bitmap = displayio.Bitmap(296, 128, 2)
    palette = displayio.Palette(2)
    palette[0], palette[1] = 0xFFFFFF, 0x000000
    root.append(displayio.TileGrid(bitmap, pixel_shader=palette))
    draw_header(root, bitmap, battery)
    line(bitmap, 0, 13, 295, 13)
    line(bitmap, 148, 15, 148, 101)
    graph_plot(root, bitmap, graphs[0], 0, "Discharge", "cfs", errors[0])
    graph_plot(root, bitmap, graphs[1], 149, "Gage height", "ft", errors[1])
    # Timestamp for the oldest of the displayed latest observations.
    times = [g.latest_time for g in graphs if g is not None and g.latest_time is not None]
    if times:
        observed = min(times)
        stamp = local_timestamp(observed)
        if available:
            # The shifted window is deliberately marked (never imply it
            # covers the preceding clock hour). Oldest displayed reading
            # supplies the timestamp and age when the two differ.
            status = "Avail " + RANGE_NAMES[index] + " " + stamp
            if now is not None:
                status += " " + observation_age(now, observed)
        else:
            status = "Obs " + stamp
            if now is not None and now-observed > GAP:
                status += " OLD"
        if any(g is not None and g.provisional for g in graphs):
            status += " P"
    else:
        status = "No data in selected range"
    add_text(root, status[:48], 3, 103)
    # Four labeled button zones at the bottom.
    for i, name in enumerate(RANGE_NAMES):
        x = i*74
        if i == index:
            for y in range(116,128):
                line(bitmap, x, y, x+73, y)
        add_text(root, name, x+25, 116, black=(i != index))
    refresh_group(root, True)

def fetch_window(session, start, end, api_key):
    """Return parallel graph and error lists in discharge, height order."""
    graphs, errors = [None, None], ["", ""]
    try:
        graphs = fetch_both(session, SITE, start, end, api_key, HTTP_TIMEOUT)
    except (CombinedUnsupported, RowLimitError) as exc:
        # Explicitly unsupported combined queries / very dense gauges:
        # try separate compact requests. Do not double requests on timeout
        # or rate-limit errors.
        print("Combined query fallback:", repr(exc))
        for i, parameter in enumerate(("00060", "00065")):
            try:
                graphs[i] = fetch(session, SITE, parameter, start, end,
                                  api_key, HTTP_TIMEOUT)
            except Exception as exc:
                print("USGS", parameter, repr(exc))
                log_exception(exc)
                errors[i] = str(exc) if isinstance(exc, RuntimeError) else "Fetch failed"
            gc.collect()
    except Exception as exc:
        print("USGS combined:", repr(exc))
        log_exception(exc)
        problem = str(exc) if isinstance(exc, RuntimeError) else "Fetch failed"
        errors = [problem, problem]
    return graphs, errors

def update(index, wake=None):
    """Sync UTC, collect both series, paint one frame and return the sleep delay."""
    graphs, errors = [None, None], ["", ""]
    now = None
    available = False
    started = time.monotonic()
    try:
        ssid = setting("CIRCUITPY_WIFI_SSID", "")
        password = setting("CIRCUITPY_WIFI_PASSWORD", "")
        if not ssid or ssid == "YOUR_WIFI":
            raise ValueError("Set WiFi in settings")
        wifi.radio.enabled = True
        if not wifi.radio.connected:
            wifi.radio.connect(ssid, password, timeout=WIFI_TIMEOUT)
        print("WiFi ready: %.1fs" % (time.monotonic()-started))
        pool = socketpool.SocketPool(wifi.radio)
        # Work in UTC; no local timezone/DST ambiguity.
        ntp = adafruit_ntp.NTP(pool, server=str(setting("NTP_HOST","pool.ntp.org")),
                              tz_offset=0, socket_timeout=10)
        rtc.RTC().datetime = ntp.datetime
        now = time.time()
        print("Clock ready: %.1fs" % (time.monotonic()-started))
        session = adafruit_requests.Session(pool, ssl.create_default_context())
        duration = HOURS[index]*3600
        start = now-duration
        api_key = str(setting("USGS_API_KEY", ""))
        fetch_started = time.monotonic()
        graphs, errors = fetch_window(session, start, now, api_key)
        # An empty success can mean telemetry is late. Keep a partial window
        # aligned to now, and leave network errors to the retry schedule.
        # Only two empty graphs justify looking up an alternate end time.
        if not any(errors) and all(g is not None and g.count == 0 for g in graphs):
            print("USGS: no observations in selected time range")
            try:
                latest_graphs = fetch_latest_both(session, SITE, now, api_key, HTTP_TIMEOUT)
                anchor = available_window_end(latest_graphs, now, duration)
                if anchor is not None:
                    print("USGS fallback window:", local_timestamp(anchor-duration),
                          "to", local_timestamp(anchor))
                    older_graphs, older_errors = fetch_window(session, anchor-duration,
                                                              anchor, api_key)
                    if any(g is not None and g.count > 0 for g in older_graphs):
                        graphs = older_graphs
                        available = anchor < now
                    errors = older_errors
            except Exception as exc:
                print("USGS available-data fallback:", repr(exc))
                log_exception(exc)
                # Keep the empty clock-based graph, but use error backoff.
                problem = str(exc) if isinstance(exc, RuntimeError) else "Fetch failed"
                errors = [problem, problem]
        print("USGS fetch + parse: %.1fs, samples %s" %
              (time.monotonic()-fetch_started,
               [g.count if g is not None else 0 for g in graphs]))
        gc.collect()
    except Exception as exc:
        print("Update:", repr(exc))
        log_exception(exc)
        errors = [str(exc)[:22], str(exc)[:22]]
    finally:
        wifi.radio.enabled = False
    # Always read the battery, including when USGS or Wi-Fi failed.
    battery = read_battery()
    print("Battery voltage:", battery, "low battery:", is_low_battery(battery))
    failed = any(errors)
    try:
        render(index, graphs, errors, now, battery, available)
    except Exception as exc:
        # Retain the low-battery backoff if rendering itself fails.
        print("Display/update error:", repr(exc))
        log_exception(exc)
        failed = True
    epoch, night_hint = schedule_clock(now, started, wake)
    low = is_low_battery(battery)
    seconds, night = choose_delay(epoch, low, failed, night_hint)
    remember_schedule(epoch, seconds, night)
    print("Schedule:", "night" if night else "day",
          "low battery:", low, "retry:", failed,
          "clock:", local_timestamp(epoch) if epoch is not None else "unknown")
    print("Update finished: %.1fs" % (time.monotonic()-started))
    print("Next refresh in %.0f minutes" % (seconds/60))
    return seconds

def released_pins():
    # Don't re-arm a still-held key immediately, otherwise it causes wake loops.
    # Normal short presses have finished long before Wi-Fi and e-paper refresh.
    ios = [digitalio.DigitalInOut(p) for p in PINS]
    try:
        for io in ios:
            io.switch_to_input(pull=digitalio.Pull.UP)
        deadline = time.monotonic()+3
        while time.monotonic() < deadline and not all(io.value for io in ios):
            time.sleep(0.05)
        return [p for p, io in zip(PINS, ios) if io.value]
    finally:
        for io in ios:
            io.deinit()

def sleep(seconds):
    pins = released_pins()
    alarms = [alarm.time.TimeAlarm(monotonic_time=time.monotonic()+seconds)]
    alarms.extend(alarm.pin.PinAlarm(pin=p, value=False, pull=True) for p in pins)
    if MODE != "light":
        # CircuitPython 11's ESP32-S2 code uses EXT1 ANY_LOW for these pins.
        # If the board rejects the alarm set, try it in light sleep.
        try:
            alarm.exit_and_deep_sleep_until_alarms(*alarms)
        except (ValueError, RuntimeError) as exc:
            print("Deep sleep unavailable; using light sleep:", repr(exc))
    return alarm.light_sleep_until_alarms(*alarms)

# Deep sleep restarts here. Light sleep returns an alarm to the loop below.
# Both paths select the range before starting the next network request.
disable_peripherals()
wake = alarm.wake_alarm
index = select_range(wake, remembered())
while True:
    remember(index)
    manual = isinstance(wake, alarm.pin.PinAlarm)
    indicator = start_indicator() if manual else None
    print("Updating", SITE, RANGE_NAMES[index])
    try:
        if UPDATE_SCREEN == "always" or (UPDATE_SCREEN == "button" and manual):
            try:
                # Pre-fetch status header also shows the measured voltage.
                wifi.radio.enabled = False
                show_updating(index, read_battery())
            except Exception as exc:
                # A status-screen failure must not suppress the data update.
                print("Updating screen:", repr(exc))
                log_exception(exc)
        seconds = update(index, wake)
    except Exception as exc:
        # E-paper/display failures should not become rapid battery-draining loops.
        print("Display/update error:", repr(exc))
        log_exception(exc)
        seconds = RETRY
    finally:
        stop_indicator(indicator)
    gc.collect()
    wake = sleep(seconds)
    index = select_range(wake, index)
