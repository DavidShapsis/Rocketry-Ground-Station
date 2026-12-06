"""Rocket Ground Station.

One program for Model Rocket V2 (Pico W Bluetooth), Model Rocket V3 (LoRa
through a USB bridge Pico), and future rockets (JSON over LoRa, USB serial or
Wi-Fi UDP). Run with:  python ground_station.py

Needs Python 3.10+ with Tkinter (the python.org Windows installer has it),
plus pyserial for USB links and bleak for Bluetooth (see requirements.txt).

The code is split into modules (all in this folder, so Update from repo
copies them): gs_app (main window, built from the gs_ui_* and gs_alerts mixins),
gs_widgets, gs_config, gs_sound, gs_core, gs_links, gs_v2, gs_assets."""

import sys

from gs_app import App  # noqa: F401  (re-exported for the launcher and tests)
from gs_config import APP_NAME, VERSION  # noqa: F401


def main():
    if sys.platform == "win32":
        try:  # sharp text on high-DPI screens
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        try:  # own taskbar entry with the app logo, even when run from Python
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DavidShapsis.RocketGroundStation")
        except Exception:
            pass
    app = App()
    launcher = sys.modules.get("rgs_launcher")
    if launcher is not None:
        launcher.CURRENT["mainloop_started"] = True
    app.mainloop()



if __name__ == "__main__":
    main()

