# Rocket Ground Station

One Windows program for every rocket:

| Profile | Rocket | Link |
|---|---|---|
| Model Rocket V3 (LoRa via USB bridge) | V3 custom flight computer | RFM95W LoRa, 915 MHz, through a Pico bridge on USB |
| Model Rocket V2 (Pico W Bluetooth) | V2 rocket Pico W | The laptop's own Bluetooth (BLE), straight to the rocket |
| Generic LoRa bridge | Future rockets | Same bridge, any address, JSON / key=value / CSV |
| Generic USB serial | Any board on a USB cable | Text lines, JSON / key=value |
| Wi-Fi UDP | Future Pi Zero or ESP32 telemetry | UDP port 5005 (changeable in Settings) |
| Simulator | None | Fake V3 flight for testing the screen |

What it shows: flight state, altitude AGL, max altitude, vertical velocity (estimated from altitude when the rocket does not send one), flight timer, battery, LoRa RSSI/SNR, packet rate, time since the last packet, live altitude and velocity graphs with event markers, an event log, the raw packets, and every field the rocket sends. Every session is saved to `logs\` as a CSV (written line by line, so a crash or a dead battery loses nothing) plus an event text file. **Open flight log** plots a saved file: a V3 `flight_NNN.csv` from the SD card, a V2 `flight_log_N.txt`, or a session log from this program.

**Top bar:** the blue text next to the title is the profile (which rocket and how to talk to it); click it to change it. **Port** is the USB device on the laptop to read from (for V3, the bridge Pico); **Refresh** rescans the ports. Then press **Connect**. The dot and text next to Connect show the link status.

**Screen layout:** the left (telemetry) and right (controls and log) panels close with the small arrow in their header and reopen from the strip left on the edge of the window. Drag the gaps between panels, or between the two graphs, to resize. The Velocity graph switch hides the second graph. The **Clear** button beside the Events / Raw / All fields tabs clears the tab you are looking at (the log files on disk are kept). The menu (three lines, top left) opens **Update from repo**, **Settings**, **Paths and info** (current session log, logs folder, app folder, which code is running), **Open flight log** and **Open logs folder**. **Settings** has pages for the profile (plus any setting that profile needs, such as the V2 Bluetooth name or the UDP port), altitude units (meters, feet or miles), velocity units (m/s, ft/s or mph), the Light/Dark theme slider, sounds, altitude/velocity text size, V2 ARM and Disarm button colors, panel switches, **Reset layout**, Update from repo and the logs folder. The layout is remembered.

**Fullscreen:** the button at the top right fills the whole screen and hides the title bar and taskbar; click it again (or press Esc or F11) to go back.

**Sounds** (Windows, can be turned off): rising chirp when V2 arms, falling chirp when it disarms, a short blip when a pad check passes, a low sad tone when a pad check fails or arming is refused, a warning when a V2 sensor flag fails, and an alarm when telemetry stops for 5 seconds mid-session, the link drops, or the rocket battery is low (under 3.5 V or 15%). Takeoff, apogee and landing get short tones. **Settings > Display > Test sounds** plays them.

It is built for an old laptop: plain Tkinter, no heavy plotting library, graphs redrawn about 3 times a second.

---

## 1. Install on the ground station laptop (Windows 10)

1. Install **Python 3.12.10, Windows installer (64-bit)** from https://www.python.org/downloads/windows/ . In the installer, tick **Add python.exe to PATH**. Keep the default options (they include Tkinter).
2. Copy this whole folder to the laptop.
3. Double-click **run_ground_station.bat**. The first run needs internet for about a minute to install the packages into a private `.venv` folder. After that it starts offline.

Or skip all of that and use the .exe (next section).

### The .exe

`RocketGroundStation.exe` is one file with everything inside (Python, Tkinter, pyserial, bleak, the ground station code). The laptop does not need Python. Put it in its own folder: it saves `logs\`, `settings.json` and downloaded code next to itself.

Ways to build it (PyInstaller has to run on Windows):

* **GitHub Actions (automatic):** push this folder to a GitHub repo. `.github/workflows/build-exe.yml` builds the .exe on every push. Open the repo's **Actions** tab, click the latest run, and download **RocketGroundStation** under Artifacts. The workflow finds this folder anywhere in the repo, but the `.github` folder must sit at the repo root.
* **On any Windows PC with Python 3.12:** double-click `build_exe.bat`. The result is `dist\RocketGroundStation.exe`.

Windows SmartScreen may warn the first time because the .exe is not code-signed: **More info**, then **Run anyway**.

### Update from repo

Open the menu (three lines, top left) and choose **Update from repo**. The link starts as https://github.com/DavidShapsis/Rocketry-Ground-Station; change it if the code moves, and the new link is remembered.

* **Check** shows the latest commit on GitHub.
* **Fetch and install** downloads the repo, finds the folder with `ground_station.py`, checks every file compiles and that everything it imports is inside the .exe, asks you to confirm, installs it, and offers a restart.
* **Restore previous** swaps back to the version before the last install. **Use built-in code** goes back to the code packed in the .exe.

Links that work: `https://github.com/OWNER/REPO`, `https://github.com/OWNER/REPO/tree/BRANCH/Some Folder` (when the ground station is in a subfolder), `OWNER/REPO`, or any link to a `.zip`. A private repo needs a GitHub token with read access to its contents (fine-grained token, Contents: read-only).

If downloaded code fails to start, the .exe says why and runs the built-in code instead, so a bad push cannot lock you out. Details go to `updater_log.txt`. You can also start it with `RocketGroundStation.exe --update` (only the updater) or `--builtin` (ignore downloaded code).

The update replaces the ground station code, not the .exe. If new code needs a Python package the .exe does not contain, the updater warns before installing; then rebuild the .exe.

### Why the Bluetooth package versions are pinned

`bleak` 3.0.2 and later list Windows 11 only. `requirements.txt` pins `bleak==3.0.1` (the last release that lists Windows 10, build 16299 or later) and PyWinRT 3.2.1 (the last release before PyWinRT 4.0). Do not upgrade them on the Windows 10 laptop.

---

## 2. Model Rocket V3 (LoRa)

A laptop cannot receive LoRa by itself, so V3 needs a **bridge**: a Pico plus an RFM95W that listens as LoRa address 2 and prints every packet to USB.

### Bridge hardware

Any Pico (Pico, Pico W, Pico 2) plus an RFM95W 915 MHz module and a 915 MHz antenna. The pins match the V3 flight computer, so a spare V3 board can also act as the bridge with no code changes, as long as its radio is powered (the remove-before-flight cutoff may keep the 3.3 V rail off on USB power alone).

| Pico pin | RFM95W pin |
|---|---|
| 3V3(OUT) | 3.3V (the RFM95W is 3.3 V only) |
| GND | GND |
| GP18 (SPI0 SCK) | SCK |
| GP19 (SPI0 TX) | MOSI |
| GP16 (SPI0 RX) | MISO |
| GP11 | NSS (CS) |
| GP12 | RESET |
| GP13 | DIO0 (G0) |

Always connect the antenna before powering the radio. The bridge only transmits if you use the uplink box.

### Bridge firmware

1. Flash MicroPython on the Pico.
2. In Thonny, copy `lora_bridge\main.py` to the Pico as `main.py`, and copy the same `ulora.py` you use on the rocket (https://github.com/martynwheeler/u-lora).
3. Unplug and replug. In Thonny's shell you should see `INFO bridge ready, 915.0 MHz, address 2` and then `INFO alive, ...` every 5 seconds. **Close Thonny** before starting the ground station, since only one program can hold the COM port.

Radio settings in the bridge match `Code/Pico/main.py` in Model Rocket V3: 915.0 MHz, `ModemConfig.Bw125Cr45Sf128`, rocket address 1 sends to ground address 2, acks off.

### Use

Plug the bridge into the laptop, click the profile (blue text in the top bar) and pick **Model Rocket V3 (LoRa via USB bridge)**, pick the COM port (the Pico is marked `[Pico]`), press **Connect**. The bridge status line shows the heartbeat. When the rocket boots you get `BOOT_COMPLETE` with its battery, then packets at about 2 Hz on the pad and in flight, plus one right away on every event.

If the bridge is unplugged it reconnects by itself when plugged back in.

---

## 3. Model Rocket V2 (Bluetooth)

The program replaces the Ground Pico W: it talks to the rocket's BLE service (named `rocketv2` by default) with the same commands and safety checks as `Ground Pico/main.py`.

* Pick **Model Rocket V2 (Pico W Bluetooth)** as the profile. **Settings > Rocket > Rocket hostname (Bluetooth name)** sets the name the app looks for (default `rocketv2`); change it if the rocket advertises another name. The Port box is not used for V2.
* **Turn off or unplug the Ground Pico W** first. The rocket accepts one Bluetooth connection at a time.
* The laptop needs Bluetooth 4.0 or newer with Bluetooth Low Energy. If it has none, any Windows-compatible USB Bluetooth 4.0+ adapter works.
* Range is pad range. V2 has no in-flight radio downlink; use it to check, arm and update on the pad, then **Open flight log** on the file from the rocket afterwards.

Controls (same rules as the Ground Pico):

| Button | Does |
|---|---|
| Status | Reads armed, test mode, drop, timeout, servo, loop/baro/IMU flags |
| Live | Polls altitude, roll, pitch and flags continuously (about 1 to 2 readings per second) |
| Pad check | 6 readings: flags 111, altitude within 5 ft of 0, spread under 1.5 ft, roll and pitch steady within 3 degrees |
| ARM | Refuses unless the servo is LOCKED; asks again if in test mode; runs the pad check; if it fails you must type ARM |
| Disarm, Lock, Eject, Free | Same letters as before; Eject asks first; the rocket ignores servo commands while armed |
| Test mode | Toggles M1 / M0 |
| Drop (ft), Timeout (s) | T and O commands, 0.5 to 50 ft and 1 to 120 s, only while disarmed |
| Update files | Over-the-air upload of rocket `.py` files (not main.py, updater.py, boot.py), 64 KB max each, SHA-256 checked, then asks to reboot |
| Rollback, Reboot rocket | K and R on the update channel |

The update passcode must match `UPDATE_PASS` in the rocket's `updater.py` (default `changeme123`). It is saved in `settings.json` next to the program.

---

## 4. Future rockets

Nothing in the program is tied to V2 or V3 beyond the profiles. The easiest route for a new rocket is to send **JSON** with these names, and it works with the Generic profiles and no setup:

```
{"t_ms": 81234, "state": "BOOST", "alt_m": 152.3, "vel_mps": 48.1, "vbat_v": 3.95, "soc_pct": 87, "event": "TAKEOFF_DETECTED"}
```

Recognised names: `t_ms`, `state`, `event`, `alt_m` (or `alt_ft`, `kf_alt_m`), `vel_mps` (or `vel_fps`, `kf_vel_mps`), `vbat_v` (or `vbat_mv`), `soc_pct`, `roll_deg`, `pitch_deg`, `yaw_deg`. Feet and millivolts are converted automatically. Any other field (gimbal angles, temperatures, GPS) is kept, shown in **All fields** and written to the log.

`key=value` lines also work (`alt=12.5 vel=3 state=BOOST`).

To keep short CSV packets (best for LoRa airtime), add a profile: copy `profiles\example_future_rocket.json`, set `"enabled": true`, give it a new `id`, and list the columns. Profiles in that folder load at startup and can replace a built-in one by using the same `id`.

Link types for profiles: `serial_bridge` (the LoRa bridge), `serial` (lines straight from a USB board), `udp` (set `udp_port`), `ble_rocketv2`, `sim`.

The bridge also accepts `TX <address> <text>` from the uplink box, so a future rocket can receive commands over LoRa. V3 does not listen for uplink yet.

---

## Files

| File | What it is |
|---|---|
| `rgs_launcher.py` | Starts the program and handles Update from repo (this becomes the .exe) |
| `ground_station.py` | Entry point: starts the app (`main()`) |
| `gs_app.py` | `App`, the main window: start-up, saved settings, theme, profiles, ports, connect and disconnect. Built from the mixins below |
| `gs_ui_layout.py` | `LayoutMixin`: builds the window; collapsible, resizable panels; CONTROLS and LOG sections |
| `gs_ui_controls.py` | `ControlsMixin`: V2, LoRa bridge and simulator control boxes, "Not connected" gating, button actions |
| `gs_ui_telemetry.py` | `TelemetryMixin`: packet handling, readouts, graphs, event log, raw view, All fields, flight log viewer |
| `gs_ui_settings.py` | `SettingsMixin`: top-left menu, paged Settings window, folders, hand-off to the updater |
| `gs_alerts.py` | `AlertsMixin`: sounds, one-shot alerts, telemetry watchdog |
| `gs_widgets.py` | Canvas widgets: `Chart`, `ToggleSwitch`, `IconButton`, `Rail` |
| `gs_sound.py` | Sound patterns and `SoundPlayer` |
| `gs_config.py` | App name and version, colors, sizes, layout defaults, field labels |
| `gs_assets.py` | The logo embedded as PNG data |
| `gs_core.py` | Profiles, packet parsing, `FlightModel`, `SessionLogger`, flight log loader (no GUI) |
| `gs_links.py` | USB serial, UDP, simulator and Bluetooth links |
| `gs_v2.py` | Model Rocket V2 Bluetooth protocol and OTA updates |
| `lora_bridge/main.py` | Firmware for the Pico + RFM95W bridge |
| `profiles/` | Extra rocket profiles (JSON) |
| `logs/` | Created on first connect: one CSV and one events file per session |
| `settings.json` | Created on exit: last profile, port, units, theme, window, profile settings (Bluetooth name, UDP port) |
| `build_exe.py`, `build_exe.bat` | Build the .exe with PyInstaller |
| `assets/` | App logo (window, taskbar and .exe icon) |
| `tools/make_logo.py` | Draws the logo (needs Pillow; only to change it) |
| `.github/workflows/build-exe.yml` | Builds the .exe on GitHub on every push |
| `app_code\`, `app_code_previous\` | Created by Update: the downloaded code and the one before it |
