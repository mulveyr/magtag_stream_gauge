# Usage and operation

[Installation](../README.md) · [Example settings](../settings.example.toml) · [Developer guide](development.md)

## Choose a station

Find a station on [USGS Water Data](https://waterdata.usgs.gov/). Look for continuous discharge (parameter `00060`) and gage height (`00065`). A station that reports only one can leave the other panel empty. The program uses the first usable series ID it encounters for each parameter.

Edit these lines in **CIRCUITPY/settings.toml** and save. Reset the board after the write finishes if it hasn't reloaded.

```toml
USGS_SITE = "04232050"
USGS_NAME = "Allen Creek"
USGS_TIMEZONE = "US/Eastern"
```

Keep the ID in quotes so leading zeros survive. The form `"USGS-04232050"` also works. Only the ID selects the data. Choose a short name so it fits beside the battery indicator.

## Change the view

Press and release a button while the board sleeps. A selects one hour, B twelve hours, C one day and D one week. Pressing the selected button requests a fresh reading. The highlighted label shows which range the board will use on timer wakes. A power loss can clear that selection.

Buttons act as wake sources. Wait for an update to finish before selecting another range. A button held for more than three seconds while the board prepares for sleep can be left out of that sleep cycle. Release it and use another button or wait for the timer.

Graphs run from oldest on the left to newest on the right. The large numbers are the latest valid values in the window. A suffix of `k` means thousands. A vertical stroke can represent several readings at the same horizontal pixel. Long breaks in reporting can leave a gap.

## Check how recent the readings are

| Display | Meaning |
| --- | --- |
| `Obs 12-17 12:30 PM EST` | The graphs cover the requested period ending at the synchronized clock time. The timestamp shows when the data was observed. |
| `OLD` | In a normal window the displayed observation time is more than MAX_GAP_MINUTES behind the clock. |
| `Avail 1h 12-17 12:30 PM EST 73m ago P` | The graph covers an earlier hour. The displayed observation was 73 minutes old at refresh. |
| `P` | At least one panel's latest sample is provisional. |
| `No readings` | The panel has no usable samples. Check the other panel and try a longer range. |
| `No data in selected range` | Neither panel has a value. Read each panel for a possible error. |
| `Battery --` | The voltage could not be measured reliably. |
| `RECHARGE BATTERY` | Measured voltage is at or below the configured threshold. |

If discharge was last reported at 12:30 and height at 12:45, the footer shows **12:30**. Each panel still shows its own latest value. The age stays fixed until the next screen refresh. E-paper can retain an image even when the board has lost power.

When both panels are empty after a successful request, the board looks up the newest observation from either sensor. It can shift the whole window back to that time. If one panel already has data, both keep the original window. Every update starts with the current window again.

## Configure the board

The table lists built-in defaults. The supplied template sets DEFAULT_RANGE_HOURS to **1**. If the key is absent, the program uses **24**. Keep text and clock times quoted and integers unquoted. Numeric settings are limited to the ranges shown.

| Key | Default | Purpose |
| --- | --- | --- |
| CIRCUITPY_WIFI_SSID | empty | Required network name |
| CIRCUITPY_WIFI_PASSWORD | empty | Network password |
| USGS_SITE | 04232050 | Numeric station ID as text |
| USGS_NAME | Allen Creek | Header label |
| USGS_TIMEZONE | US/Eastern | Local observation time and night schedule |
| USGS_API_KEY | empty | Optional key sent in the X-Api-Key header |
| DEFAULT_RANGE_HOURS | 24 | Choose 1, 12, 24 or 168 hours |
| UPDATE_MINUTES | 15 | Daytime sleep, 1–1440 minutes |
| ERROR_RETRY_MINUTES | 15 | Sleep after a failed update, 1–1440 minutes |
| USGS_NIGHT_START | 23:00 | Local start, inclusive |
| USGS_NIGHT_END | 08:00 | Local end, exclusive |
| USGS_NIGHT_REFRESH_SECONDS | 1800 | Overnight minimum, 60–86400 seconds |
| LOW_BATTERY_MV | 3600 | Warning threshold, 2500–4500 millivolts |
| LOW_BATTERY_REFRESH_MINUTES | 60 | Low-battery minimum, 0–1440 minutes. Zero keeps the warning and disables the extra delay. |
| SLEEP_MODE | deep | Use `"light"` to keep the program in memory. Deep sleep restarts it on wake. |
| UPDATE_SCREEN | button | `"button"` for manual wakes, `"always"` for every update, `"off"` to skip the progress screen |
| UPDATE_LED | 1 | On manual wake, 1 lights the board LED during the update, 0 disables it |
| MAX_GAP_MINUTES | 72 | 1–10080 minutes. Controls both line breaks between plotted columns and the OLD marker. |
| WIFI_TIMEOUT_SECONDS | 20 | Connection timeout, 5–120 seconds |
| HTTP_TIMEOUT_SECONDS | 25 | Per-request timeout, 5–120 seconds |
| NTP_HOST | pool.ntp.org | Time server contacted before fetching observations |

Supported zone names are case-sensitive. Unrecognized names fall back to US/Eastern.

| Region | Accepted values |
| --- | --- |
| Eastern | US/Eastern, America/New_York |
| Central | US/Central, America/Chicago |
| Mountain | US/Mountain, America/Denver |
| Pacific | US/Pacific, America/Los_Angeles |
| Alaska | US/Alaska, America/Anchorage |
| Fixed offsets | America/Phoenix, US/Hawaii, Pacific/Honolulu, UTC |

## Predict the next wake

Sleep starts after the update, so elapsed time between two finished screens includes processing time. Night hours can span midnight. Set start and end equal to disable the night schedule.

1. Start with the normal interval or the error retry interval. A successful empty response uses the normal interval.
2. At night, use the longest of that delay, the normal interval and the overnight minimum.
3. Apply the low-battery minimum when the measured voltage is low. A positive low-battery minimum takes priority over waking at a day/night boundary.
4. Otherwise, if the interval changes at the next boundary, shorten sleep to reach it. Sleep lasts at least 60 seconds.

For example, with the supplied settings a daytime update finishing at 10:55 PM schedules a wake in five minutes. At 11 PM the next sleep is 30 minutes. At 7:55 AM a low battery can extend sleep until 8:55 AM. A button can still wake the board early.

## Troubleshoot

Open the board's USB serial console and reset it. Look for `WiFi ready`, `Clock ready`, sample counts in discharge/height order, battery voltage, `Schedule` and `Next refresh`. The panel shows only the first 22 characters of an error.

| Symptom | What to check |
| --- | --- |
| No CIRCUITPY drive | Check the USB data cable and board firmware. |
| Import error | Check the root location of gauge.py, the lib directory and the CircuitPython major version. |
| Set WiFi in settings | Check the filename, spelling and quotes. Replace YOUR_WIFI with the actual network name. |
| Wi-Fi connects but the clock fails | Check DNS and access to the configured NTP server over UDP port 123. A failed time sync stops the data request. |
| USGS HTTP 429 | Let the timer retry. Increase the retry interval and consider configuring a USGS API key. |
| Fetch failed | Read the serial exception. Check internet access and station ID. Try a shorter window if a large request times out. |
| Wrong local time | Check the exact zone name. The board keeps its internal clock in UTC. |
| Deep sleep unavailable | The program tries light sleep. Check the firmware and serial error if this persists. |
