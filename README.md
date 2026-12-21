# MagTag USGS Stream Gauge

Track streamflow and gage height on the original **Adafruit MagTag**. The 296 × 128 e-paper screen shows the latest reading and a history graph for each measurement. Press a button to compare the last hour with the past week.

The example configuration follows [Allen Creek near Penfield, NY](https://waterdata.usgs.gov/monitoring-location/USGS-04232050/). To follow another station, change its ID, display name and time zone in one file. The MagTag fetches data directly from USGS over Wi-Fi.

| Button | A | B | C | D |
| --- | --- | --- | --- | --- |
| History | 1 hour | 12 hours | 24 hours | 7 days |
| Screen label | `1h` | `12h` | `1d` | `1w` |

## Install

You need an original ESP32-S2 MagTag running [CircuitPython 11](https://circuitpython.org/board/adafruit_magtag_2.9_grayscale/), a USB data cable and Wi-Fi with internet access. The project includes the required CircuitPython libraries in [lib/](lib/). A battery is optional.

1. Connect the MagTag. Open the **CIRCUITPY** drive and back up any existing project.
2. Copy [settings.example.toml](settings.example.toml) to the root of the drive as **settings.toml**. Edit that copy with a plain-text editor. Enter your Wi-Fi name and password. Leave the API key blank unless you have one.
3. Copy the contents of **lib/** into **CIRCUITPY/lib/**. Check that `adafruit_requests.mpy` sits directly inside that directory.
4. Copy [gauge.py](gauge.py) to the drive root, followed by [code.py](code.py). Let the board reload, or press Reset once after all writes finish.

On the first successful update, look for the station name, two graph panels and a highlighted range. The example starts on **1h**. Wait for the screen to settle, then press and release **C**. The display should show **Updating...** followed by the 24-hour view.

**Keep credentials private.** Store them only in the device's settings.toml. The repository template contains placeholders. Verify that your Git history is free of credentials before publishing.

## Read the display

- **Discharge** measures flow in cubic feet per second (cfs). **Gage height** measures water level in feet relative to the station's reference level. Each graph has its own vertical scale.
- **Obs** gives the observation time in the configured zone. **Avail** means the graph covers an earlier period because the selected period had no readings. Check the timestamp before interpreting the values.
- The example sleeps for 15 minutes between daytime updates and at least 30 minutes overnight, subject to schedule boundaries. A low battery extends sleep to at least an hour.

See the [usage and operation guide](docs/operation.md) for station selection, settings, status messages, sleep behavior and troubleshooting. See the [developer guide](docs/development.md) for the data path, test command and hardware checks.
