"""Builds dist/RocketGroundStation.exe with PyInstaller (run on Windows).

    python -m pip install -r requirements.txt pyinstaller==6.22.3
    python build_exe.py

The .exe holds the launcher (rgs_launcher.py), Python, Tkinter, pyserial, bleak
and a copy of the ground station code ("built-in code"). The ground station
code is packed as plain files, not compiled in, so "Update from repo" can swap
it for newer code without rebuilding the .exe.
"""
import os
import sys

import PyInstaller.__main__

HERE = os.path.dirname(os.path.abspath(__file__))
# every ground station module: ground_station.py plus all gs_*.py in this folder
APP_FILES = ["ground_station.py"] + sorted(f for f in os.listdir(HERE) if f.startswith("gs_") and f.endswith(".py"))

os.chdir(HERE)
args = [
    "rgs_launcher.py",
    "--noconfirm", "--clean", "--onefile", "--windowed",
    "--name", "RocketGroundStation",
    "--collect-submodules", "bleak",
    "--collect-submodules", "winrt",
    "--hidden-import", "serial.tools.list_ports",
]
for f in APP_FILES:
    args += ["--add-data", "{}{}builtin_code".format(f, os.pathsep)]
    args += ["--exclude-module", os.path.splitext(f)[0]]
for folder in ("profiles", "assets"):
    if os.path.isdir(folder):
        args += ["--add-data", "{0}{1}builtin_code/{0}".format(folder, os.pathsep)]
if os.path.isfile(os.path.join("assets", "logo.ico")):
    args += ["--icon", os.path.join("assets", "logo.ico")]

print("PyInstaller", " ".join(args))
PyInstaller.__main__.run(args)
exe = os.path.join(HERE, "dist", "RocketGroundStation.exe" if sys.platform == "win32" else "RocketGroundStation")
print("\nBuilt:", exe if os.path.exists(exe) else "(not found, check the output above)")
