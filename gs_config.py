"""Constants shared by the ground station UI: name and version, colors, sizes,
layout defaults, field labels and small font / axis helpers."""

import math
import os
import tkinter.font as tkfont

APP_NAME = "Rocket Ground Station"

VERSION = "1.5"

PALETTES = {
    "night": {
        "bg": "#0f1419", "panel": "#171d24", "panel2": "#1e262f", "fg": "#e6edf3",
        "muted": "#8b98a5", "grid": "#2a333d", "accent": "#4ea1ff", "alt": "#4ea1ff",
        "vel": "#f0a04b", "good": "#3fb950", "warn": "#d29922", "bad": "#f85149",
        "entry": "#0b0f14", "mark": "#a371f7",
    },
    "day": {
        "bg": "#f3f5f7", "panel": "#ffffff", "panel2": "#e9edf1", "fg": "#111418",
        "muted": "#4d5966", "grid": "#d5dbe1", "accent": "#0b63ce", "alt": "#0b63ce",
        "vel": "#c4600a", "good": "#1a7f37", "warn": "#9a6700", "bad": "#cf222e",
        "entry": "#ffffff", "mark": "#8250df",
    },
}

READOUT_SIZES = {"Small": (24, 16), "Medium": (30, 20), "Large": (38, 24), "Extra large": (46, 28)}

ARM_COLORS = {"Red": "#e5484d", "Orange": "#f76b15", "Purple": "#8e4ec6"}

DISARM_COLORS = {"Blue": "#2f81f7", "Green": "#2da44e", "Gray": "#6e7781"}

STATE_COLORS = {
    "PAD": "accent", "BOOST": "bad", "COAST": "warn", "APOGEE": "mark",
    "DESCENT": "accent", "LANDED": "good", "SAFE": "good", "ARMED": "bad",
}

TELEMETRY_TIMEOUT_S = 5.0

LOW_BATT_V, LOW_SOC_PCT = 3.5, 15

WINDOWS = [("Last 30 s", 30), ("Last 2 min", 120), ("Last 10 min", 600), ("All", None)]

FIELD_LABELS = {
    "t_ms": "Rocket time (ms)", "state": "State", "event": "Event", "alt_m": "Altitude (m)",
    "vel_mps": "Vertical velocity (m/s)", "vbat_v": "Battery (V)", "soc_pct": "Charge (%)",
    "roll_deg": "Roll (deg)", "pitch_deg": "Pitch (deg)", "yaw_deg": "Yaw (deg)",
    "rssi_dbm": "Signal RSSI (dBm)", "snr_db": "Signal SNR (dB)", "loop_ok": "Flight loop OK",
    "baro_ok": "Barometer OK", "imu_ok": "IMU OK", "servo": "Servo", "drop_ft": "Apogee drop (ft)",
    "timeout_s": "Backup timeout (s)", "t_s": "Rocket time (s)",
}

FIELD_ORDER = ["state", "event", "alt_m", "vel_mps", "vbat_v", "soc_pct", "rssi_dbm", "snr_db",
               "roll_deg", "pitch_deg", "yaw_deg", "t_ms"]

DEFAULT_LAYOUT = {"left": True, "right": True, "vel": True, "ctx": True, "log": True,
                  "left_w": 320, "right_w": 360, "vel_frac": 0.55}

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")

def ui_font():
    fams = set(tkfont.families())
    for f in ("Segoe UI", "Helvetica Neue", "DejaVu Sans", "Arial"):
        if f in fams:
            return f
    return "TkDefaultFont"



def mono_font():
    fams = set(tkfont.families())
    for f in ("Consolas", "Cascadia Mono", "DejaVu Sans Mono", "Courier New"):
        if f in fams:
            return f
    return "TkFixedFont"



# display units: factor from SI (m, m/s) and decimals shown in the big readouts
M_PER_MILE = 1609.344   # exact
ALT_UNITS = {"m": (1.0, 1), "ft": (3.28084, 1), "mi": (1.0 / M_PER_MILE, 3)}
VEL_UNITS = {"m/s": (1.0, 1), "ft/s": (3.28084, 1), "mph": (3600.0 / M_PER_MILE, 1)}


def nice_step(span, target=5):
    if span <= 0 or not math.isfinite(span):
        return 1.0
    raw = span / target
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag



MARK_LABELS = {"TAKEOFF_DETECTED": "TAKEOFF", "LAUNCH": "TAKEOFF", "LIFTOFF": "TAKEOFF",
               "MOTOR_BURNOUT": "BURNOUT", "APOGEE_DETECTED": "APOGEE", "SERVO_DEPLOYED": "DEPLOY",
               "LANDED": "LANDED"}
