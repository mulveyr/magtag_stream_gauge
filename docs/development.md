# How the monitor works

[README](../README.md) · [Operation and settings](operation.md)

## Follow one wake cycle

1. [code.py](../code.py) maps a pin alarm to a range index. On timer wakes it restores the selection. The optional progress screen starts refreshing while the network work proceeds.
2. `update()` connects to Wi-Fi, synchronizes the RTC to UTC and fixes the end time for this request. Local time conversion happens only for display and scheduling.
3. `fetch_window()` asks [gauge.py](../gauge.py) for both parameters in one CSV request. HTTP 400 or 422, a missing parameter column or a response reaching 50,000 rows triggers separate requests. A timeout or HTTP 429 goes to the retry schedule.
4. A successful, completely empty result triggers a latest-observation lookup. One bin per parameter suffices for that lookup. If telemetry has caught up, retry the original window once. Otherwise end the full-duration query at the freshest valid observation. No history is stored in flash.
5. The radio turns off before battery sampling. The board draws both panels, waits for the final refresh and computes the sleep delay. The footer uses the older of the two latest readings so a fresh sensor cannot mask a stale one.

## Fit a week into 107 columns

`lines()` joins partial records across network chunks. `parse_csv_series()` locates fields by header name and routes each record by parameter. It caches UTC midnight for the current date so most rows need only a time-of-day calculation.

`Graph.add()` maps each timestamp to a column by its fraction of the time window. Each occupied column holds six numbers in this order.

| Positions | Contents | Drawing purpose |
| --- | --- | --- |
| 0, 1 | Minimum and maximum | Draw the vertical extent, including brief spikes |
| 2, 3 | Earliest time and value | Connect into the column |
| 4, 5 | Latest time and value | Connect out of the column |

For readings of 12, 20 and 13 cfs within a single column, the vertical line reaches 20 even though the line to the next column starts at 13. A gap longer than the configured threshold breaks the connection between columns. Gaps within one column cannot be resolved. Graph storage grows with screen width, independent of the sample count.

## Sleep memory

Bytes 0–1 hold the range marker and index. Bytes 2–7 hold a schedule marker, four bytes for the estimated UTC timer wake and a night flag. If synchronization fails, the scheduler can use a plausible RTC, then a retained timer estimate on a timer wake, then a day/night hint. A manual wake may occur early, so the planned wake timestamp is unreliable in that case. This fallback controls sleep only.

## Test locally

Run from the repository root with Python 3.10 or later and a UTC host clock for time conversions. On Linux or macOS run the following command.

```sh
TZ=UTC python3 -m unittest discover -v
```

The suite uses the standard library. [host_helpers.py](../host_helpers.py) loads selected function definitions without importing hardware modules or starting the infinite loop.

- [test_gauge.py](../test_gauge.py) exercises streamed CSV, fallback requests, errors and footer text.
- [test_battery.py](../test_battery.py) checks ADC sampling, warning layout and sleep after failures.
- [test_schedule.py](../test_schedule.py) checks overnight boundaries, daylight saving, retained state and battery priority.

## Verify on the board

Check each button after the board sleeps. Confirm a timer wake preserves the selected range. Compare both panels with the station page at matching observation times, allowing for rounding. Watch the serial console for sample counts and the calculated sleep delay. Test battery operation with USB disconnected. Desktop tests cannot validate physical alarms, radio connectivity, voltage calibration or the e-paper refresh.
