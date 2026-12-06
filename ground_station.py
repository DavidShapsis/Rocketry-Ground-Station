"""Rocket Ground Station.

One program for Model Rocket V2 (Pico W Bluetooth), Model Rocket V3 (LoRa
through a USB bridge Pico), and future rockets (JSON over LoRa, USB serial or
Wi-Fi UDP). Run with:  python ground_station.py

Needs Python 3.10+ with Tkinter (the python.org Windows installer has it),
plus pyserial for USB links and bleak for Bluetooth (see requirements.txt).
"""

import json
import math
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, simpledialog, ttk

import gs_core
from gs_core import FT_PER_M, FlightModel, SessionLogger, load_flight_log, load_profiles, parse_text
from gs_links import BleV2Link, SerialLink, SimLink, UdpLink, list_serial_ports

APP_NAME = "Rocket Ground Station"
VERSION = "1.2"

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

# (frequency Hz, ms) steps, 0 Hz = pause. Kept short and only for things worth hearing.
SOUNDS = {
    "armed":    [(880, 90), (0, 40), (1320, 160)],                         # rising: armed
    "disarmed": [(1320, 90), (0, 40), (880, 160)],                         # falling: safe
    "ok":       [(1500, 70)],                                              # pad check passed
    "fail":     [(523, 180), (0, 30), (392, 340)],                         # sad: check failed / refused
    "warn":     [(1000, 150), (0, 90), (1000, 150)],                       # something needs a look
    "alarm":    [(1800, 140), (0, 90), (1800, 140), (0, 90), (1800, 140)],  # critical: link / telemetry lost
    "takeoff":  [(1200, 120)],
    "apogee":   [(1500, 90), (0, 50), (1500, 90)],
    "landed":   [(900, 110), (0, 40), (1200, 110), (0, 40), (1500, 180)],
}
EVENT_SOUNDS = {"TAKEOFF_DETECTED": "takeoff", "APOGEE_DETECTED": "apogee", "LANDED": "landed"}
TELEMETRY_TIMEOUT_S = 5.0
LOW_BATT_V, LOW_SOC_PCT = 3.5, 15


class SoundPlayer:
    """Plays one pattern at a time on a worker thread (winsound.Beep blocks).
    The same sound is not repeated within 2 s, so nothing stacks up."""

    def __init__(self):
        self.q = queue.Queue(maxsize=4)
        self.last = {}
        self.ok = sys.platform == "win32"
        if self.ok:
            threading.Thread(target=self._run, daemon=True).start()

    def play(self, name):
        now = time.monotonic()
        if not self.ok or name not in SOUNDS or now - self.last.get(name, -10) < 2.0:
            return
        self.last[name] = now
        try:
            self.q.put_nowait(name)
        except queue.Full:
            pass

    def _run(self):
        try:
            import winsound
        except ImportError:
            self.ok = False
            return
        while True:
            name = self.q.get()
            for freq, ms in SOUNDS[name]:
                try:
                    if freq:
                        winsound.Beep(freq, ms)
                    else:
                        time.sleep(ms / 1000.0)
                except Exception:
                    time.sleep(ms / 1000.0)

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


class Chart(tk.Canvas):
    """Light strip chart drawn straight on a Tk canvas (cheap on old laptops)."""

    def __init__(self, master, title, **kw):
        super().__init__(master, highlightthickness=0, **kw)
        self.title = title

    def draw(self, xs, ys, x0, x1, pal, color, unit, marks=(), fonts=None, labels=True):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 50 or h < 40:
            return
        f_small = fonts["small"]
        L, R, B = 58, 12, 22
        pw = w - L - R
        if x1 - x0 <= 0:
            x1 = x0 + 1
        sx = pw / (x1 - x0)
        X = lambda x: L + (x - x0) * sx
        # event markers: labels go in their own strip above the plot, never on the data
        shown = [(t, MARK_LABELS[n]) for t, n in marks if n in MARK_LABELS and x0 <= t <= x1]
        placed, lane_end = [], []
        if labels and shown:
            fnt = tkfont.Font(font=f_small)
            for t, label in shown:
                xx = X(t)
                tw = fnt.measure(label)
                lx = min(xx + 3, L + pw - tw)            # keep inside the chart width
                lane = next((i for i, e in enumerate(lane_end) if e < lx), len(lane_end))
                if lane == len(lane_end):
                    lane_end.append(0)
                lane_end[lane] = lx + tw + 8
                placed.append((xx, lx, lane, label))
        T = 22 + 14 * len(lane_end)
        ph = h - T - B
        if ph < 20:
            return
        self.create_text(L, 4, text="{} ({})".format(self.title, unit), anchor="nw",
                         fill=pal["muted"], font=f_small)
        pts = [(x, y) for x, y in zip(xs, ys) if x0 <= x <= x1 and y == y]
        if pts:
            lo = min(p[1] for p in pts)
            hi = max(p[1] for p in pts)
        else:
            lo, hi = 0.0, 1.0
        lo, hi = min(lo, 0.0), max(hi, 0.0)
        if hi - lo < 1.0:
            hi = lo + 1.0
        pad = (hi - lo) * 0.08
        lo, hi = lo - pad, hi + pad
        sy = ph / (hi - lo)
        Y = lambda y: T + ph - (y - lo) * sy
        # grid
        st = nice_step(hi - lo, 4)
        v = math.ceil(lo / st) * st
        while v <= hi:
            yy = Y(v)
            self.create_line(L, yy, L + pw, yy, fill=pal["grid"], width=2 if abs(v) < 1e-9 else 1)
            if yy > T + 6:                       # no tick label jammed against the top edge
                self.create_text(L - 6, yy, text="{:g}".format(round(v, 6)), anchor="e",
                                 fill=pal["muted"], font=f_small)
            v += st
        stx = nice_step(x1 - x0, 6)
        v = math.ceil(x0 / stx) * stx
        while v <= x1:
            xx = X(v)
            self.create_line(xx, T, xx, T + ph, fill=pal["grid"])
            self.create_text(xx, T + ph + 4, text="{:g}s".format(round(v, 3)), anchor="n", fill=pal["muted"], font=f_small)
            v += stx
        self.create_rectangle(L, T, L + pw, T + ph, outline=pal["grid"])
        for t, label in shown:
            xx = X(t)
            self.create_line(xx, T, xx, T + ph, fill=pal["mark"], dash=(4, 3))
        for xx, lx, lane, label in placed:
            ly = 20 + 14 * lane
            self.create_line(xx, ly + 7, xx, T, fill=pal["mark"], dash=(2, 2))
            self.create_text(lx, ly, text=label, anchor="nw", fill=pal["mark"], font=f_small)
        if len(pts) >= 2:
            step = max(1, len(pts) // (pw * 2))
            sel = pts[::step]
            if sel[-1] is not pts[-1]:
                sel.append(pts[-1])
            coords = []
            for x, y in sel:
                coords.extend((X(x), Y(y)))
            self.create_line(*coords, fill=color, width=2)
        if pts:
            x, y = pts[-1]
            self.create_oval(X(x) - 3, Y(y) - 3, X(x) + 3, Y(y) + 3, fill=color, outline="")


class ToggleSwitch(tk.Canvas):
    """iOS-style on/off switch bound to a BooleanVar."""

    W, H = 40, 22

    def __init__(self, master, variable, pal_ref, bg_role="panel", command=None):
        super().__init__(master, width=self.W, height=self.H, highlightthickness=0, bd=0, cursor="hand2")
        self.var = variable
        self.pal_ref = pal_ref
        self.bg_role = bg_role
        self.command = command
        self.bind("<Button-1>", self._click)
        self._trace = variable.trace_add("write", lambda *a: self.redraw())
        self.bind("<Destroy>", self._on_destroy)
        self.redraw()

    def _on_destroy(self, _e):
        try:
            self.var.trace_remove("write", self._trace)
        except (tk.TclError, ValueError):
            pass

    def _click(self, _e=None):
        self.var.set(not self.var.get())
        if self.command:
            self.command()

    def redraw(self):
        if not self.winfo_exists():
            return
        p = self.pal_ref()
        self.delete("all")
        self.configure(bg=p[self.bg_role])
        on = bool(self.var.get())
        h, w, r = self.H, self.W, self.H / 2 - 1
        track = p["accent"] if on else p["grid"]
        self.create_oval(1, 1, h - 1, h - 1, fill=track, outline=track)
        self.create_oval(w - h + 1, 1, w - 1, h - 1, fill=track, outline=track)
        self.create_rectangle(r + 1, 1, w - r - 1, h - 1, fill=track, outline=track)
        kx = w - r - 1 if on else r + 1
        self.create_oval(kx - r + 3, 4, kx + r - 3, h - 4, fill="#ffffff", outline="")


class IconButton(tk.Canvas):
    """Small drawn icon (no font or emoji needed): left, right, up, down, eye, eye_off, gear."""

    def __init__(self, master, kind, pal_ref, command=None, size=22, bg_role="panel", tip=None):
        super().__init__(master, width=size, height=size, highlightthickness=0, bd=0, cursor="hand2")
        self.kind, self.pal_ref, self.command, self.size, self.bg_role = kind, pal_ref, command, size, bg_role
        self._hover = False
        self.bind("<Button-1>", lambda e: self.command and self.command())
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self.redraw()

    def _set_hover(self, h):
        self._hover = h
        self.redraw()

    def set_kind(self, kind):
        self.kind = kind
        self.redraw()

    def redraw(self):
        if not self.winfo_exists():
            return
        p = self.pal_ref()
        s = self.size
        self.delete("all")
        self.configure(bg=p[self.bg_role])
        if self._hover:
            self.create_oval(1, 1, s - 1, s - 1, fill=p["grid"], outline="")
        c = p["fg"] if self._hover else p["muted"]
        m, k = s / 2, s * 0.22
        if self.kind == "left":
            self.create_polygon(m + k * 0.6, m - k, m - k * 0.7, m, m + k * 0.6, m + k, fill=c, outline=c)
        elif self.kind == "right":
            self.create_polygon(m - k * 0.6, m - k, m + k * 0.7, m, m - k * 0.6, m + k, fill=c, outline=c)
        elif self.kind == "down":
            self.create_polygon(m - k, m - k * 0.6, m + k, m - k * 0.6, m, m + k * 0.7, fill=c, outline=c)
        elif self.kind == "up":
            self.create_polygon(m - k, m + k * 0.6, m + k, m + k * 0.6, m, m - k * 0.7, fill=c, outline=c)
        elif self.kind in ("eye", "eye_off"):
            pts = [2, m, m, m - s * 0.32, s - 2, m, m, m + s * 0.32]
            self.create_polygon(*pts, smooth=True, outline=c, fill="", width=1.6)
            r = s * 0.13
            self.create_oval(m - r, m - r, m + r, m + r, fill=c, outline=c)
            if self.kind == "eye_off":
                self.create_line(4, s - 4, s - 4, 4, fill=c, width=2)
        elif self.kind == "menu":
            for dy in (-0.22, 0, 0.22):
                y = m + s * dy
                self.create_line(s * 0.24, y, s * 0.76, y, fill=c, width=max(2, s * 0.09), capstyle="round")
        elif self.kind == "gear":
            ro, ri = s * 0.42, s * 0.30
            pts = []
            for i in range(16):
                a = math.pi * 2 * i / 16 + math.pi / 16
                rr = ro if i % 2 == 0 else ri
                for da in (-0.17, 0.17):
                    pts += [m + rr * math.cos(a + da), m + rr * math.sin(a + da)]
            self.create_polygon(*pts, fill=c, outline=c)
            r = s * 0.12
            self.create_oval(m - r, m - r, m + r, m + r, fill=p[self.bg_role], outline="")


class Rail(tk.Canvas):
    """Thin strip shown in place of a collapsed panel. Click it to open the panel again."""

    def __init__(self, master, side, label, pal_ref, command):
        super().__init__(master, width=26, highlightthickness=0, bd=0, cursor="hand2")
        self.side, self.label, self.pal_ref, self.command = side, label, pal_ref, command
        self.bind("<Button-1>", lambda e: command())
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Enter>", lambda e: self.redraw(True))
        self.bind("<Leave>", lambda e: self.redraw(False))

    def redraw(self, hover=False):
        p = self.pal_ref()
        self.delete("all")
        self.configure(bg=p["panel2"] if hover else p["panel"])
        c = p["fg"] if hover else p["muted"]
        m, k = 13, 6
        if self.side == "left":      # panel on the left: arrow points right to open it
            self.create_polygon(m - 3, 14, m + 4, 20, m - 3, 26, fill=c, outline=c)
        else:
            self.create_polygon(m + 3, 14, m - 4, 20, m + 3, 26, fill=c, outline=c)
        self.create_text(m, 40, text=self.label, angle=90 if self.side == "left" else 270,
                         anchor="e" if self.side == "left" else "w", fill=c,
                         font=(ui_font(), 9, "bold"))


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("{} {}".format(APP_NAME, VERSION))
        self.q = queue.Queue()
        self.settings_path = os.path.join(gs_core.app_dir(), "settings.json")
        self.settings = self._load_settings()
        self.profiles, prof_errors = load_profiles()
        self.model = FlightModel()
        self.link = None
        self.logger = None
        self.profile = None
        self.file_view = None
        self.units = self.settings.get("units", "m")
        self.theme = self.settings.get("theme", "night")
        self.pal = PALETTES[self.theme]
        self._styled = []
        self._chart_dirty = True
        self._raw_lines = 0
        self.v2_info = {}

        fam, mono = ui_font(), mono_font()
        self.fonts = {
            "small": (fam, 9), "norm": (fam, 10), "bold": (fam, 10, "bold"),
            "label": (fam, 9, "bold"), "big": (fam, 30, "bold"), "mid": (fam, 16, "bold"),
            "state": (fam, 20, "bold"), "mono": (mono, 9), "title": (fam, 12, "bold"),
        }
        self.icons = self._load_icons()
        if self.icons:
            try:
                self.iconphoto(True, *[self.icons[n] for n in (256, 48, 32, 16) if n in self.icons])
            except tk.TclError:
                pass
        self.dark_var = tk.BooleanVar(value=self.theme == "night")
        self.sound_var = tk.BooleanVar(value=self.settings.get("sound", True))
        self.units_var = tk.StringVar(value=self.units)
        self.layout = dict(DEFAULT_LAYOUT)
        self.layout.update(self.settings.get("layout") or {})
        self.left_var = tk.BooleanVar(value=self.layout["left"])
        self.right_var = tk.BooleanVar(value=self.layout["right"])
        self.vel_var = tk.BooleanVar(value=self.layout["vel"])
        self.readout_var = tk.StringVar(value=self.settings.get("readout_size", "Medium"))
        if self.readout_var.get() not in READOUT_SIZES:
            self.readout_var.set("Medium")
        self.arm_color_var = tk.StringVar(value=self.settings.get("arm_color", "Red"))
        if self.arm_color_var.get() not in ARM_COLORS:
            self.arm_color_var.set("Red")
        self.disarm_color_var = tk.StringVar(value=self.settings.get("disarm_color", "Blue"))
        if self.disarm_color_var.get() not in DISARM_COLORS:
            self.disarm_color_var.set("Blue")
        big, state = READOUT_SIZES[self.readout_var.get()]
        self.fonts["big"] = (self.fonts["big"][0], big, "bold")
        self.fonts["state"] = (self.fonts["state"][0], state, "bold")
        self.settings_win = None
        self.sounds = SoundPlayer()
        self._alerts = set()          # alerts already raised, so each one sounds once
        self._live_on = False
        self._follow = {}
        self._view_text = None
        if self.settings.get("geometry"):
            self.geometry(self.settings["geometry"])
        else:
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            self.geometry("{}x{}+0+0".format(min(1366, sw - 20), min(760, sh - 90)))
            if sys.platform == "win32":
                self.after(10, lambda: self.state("zoomed"))
        self.minsize(900, 580)
        self._build()
        self.apply_theme()
        self.dark_var.trace_add("write", self.set_dark)
        self.units_var.trace_add("write", self.set_units)
        self.readout_var.trace_add("write", self.set_readout_size)
        self.arm_color_var.trace_add("write", lambda *a: self.apply_theme())
        self.disarm_color_var.trace_add("write", lambda *a: self.apply_theme())
        for var in (self.left_var, self.right_var, self.vel_var):
            var.trace_add("write", self.apply_layout)
        self._select_profile(self.settings.get("profile", "v3_lora"))
        self.refresh_ports()
        for e in prof_errors:
            self.log_event("Profile file skipped: " + e, "warn")
        self.log_event("{} {} ready. Pick a profile and press Connect.".format(APP_NAME, VERSION))
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(50, self._drain)
        self.after(250, self._tick)

    # ------------------------------------------------------------------ settings
    def _load_icons(self):
        icons = {}
        try:
            import gs_assets
            embedded = gs_assets.LOGO_PNG
        except Exception:
            embedded = {}
        for n in (16, 32, 48, 64, 256):
            path = os.path.join(ASSETS, "logo_{}.png".format(n))
            try:
                if os.path.isfile(path):
                    icons[n] = tk.PhotoImage(master=self, file=path)
                elif n in embedded:
                    icons[n] = tk.PhotoImage(master=self, data=embedded[n])
            except tk.TclError:
                pass
        return icons

    def _load_settings(self):
        try:
            with open(self.settings_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_settings(self):
        s = self.settings
        try:
            self._capture_layout()
        except tk.TclError:
            pass
        s.update(units=self.units, theme=self.theme, geometry=self.geometry(), layout=self.layout,
                 profile=self.profile["id"] if self.profile else None,
                 port=self.port_var.get().split(" - ")[0], sound=self.sound_var.get(),
                 update_pass=self.pass_var.get(), window=self.window_var.get(),
                 readout_size=self.readout_var.get(), arm_color=self.arm_color_var.get(),
                 disarm_color=self.disarm_color_var.get())
        try:
            with open(self.settings_path, "w", encoding="utf-8") as f:
                json.dump(s, f, indent=2)
        except OSError:
            pass

    # ------------------------------------------------------------------ styling
    def style(self, widget, **roles):
        self._styled.append((widget, roles))
        return widget

    def apply_theme(self):
        p = self.pal
        self.configure(bg=p["bg"])
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        f = self.fonts
        st.configure(".", background=p["panel"], foreground=p["fg"], fieldbackground=p["entry"],
                     bordercolor=p["grid"], lightcolor=p["panel"], darkcolor=p["panel"], font=f["norm"])
        st.configure("TFrame", background=p["panel"])
        st.configure("Bg.TFrame", background=p["bg"])
        st.configure("TLabel", background=p["panel"], foreground=p["fg"])
        st.configure("Muted.TLabel", background=p["panel"], foreground=p["muted"])
        st.configure("Link.TLabel", background=p["panel"], foreground=p["accent"])
        st.configure("TRadiobutton", background=p["panel"], foreground=p["fg"], indicatorcolor=p["entry"])
        st.map("TRadiobutton", background=[("active", p["panel"])],
               indicatorcolor=[("selected", p["accent"])])
        st.configure("TSeparator", background=p["grid"])
        st.configure("TScrollbar", background=p["panel2"], troughcolor=p["entry"], arrowcolor=p["muted"])
        st.configure("TButton", background=p["panel2"], foreground=p["fg"], padding=(8, 4))
        st.map("TButton", background=[("active", p["grid"]), ("disabled", p["panel"])],
               foreground=[("disabled", p["muted"])])
        st.configure("Accent.TButton", background=p["accent"], foreground="#ffffff")
        st.map("Accent.TButton", background=[("active", p["accent"])])
        st.configure("Arm.TButton", background=ARM_COLORS[self.arm_color_var.get()], foreground="#ffffff")
        st.map("Arm.TButton", background=[("active", ARM_COLORS[self.arm_color_var.get()])])
        st.configure("Disarm.TButton", background=DISARM_COLORS[self.disarm_color_var.get()], foreground="#ffffff")
        st.map("Disarm.TButton", background=[("active", DISARM_COLORS[self.disarm_color_var.get()])])
        st.configure("Danger.TButton", background=p["bad"], foreground="#ffffff")
        st.map("Danger.TButton", background=[("active", p["bad"])])
        st.configure("TCheckbutton", background=p["panel"], foreground=p["fg"])
        st.map("TCheckbutton", background=[("active", p["panel"])])
        st.configure("TCombobox", fieldbackground=p["entry"], background=p["panel2"], foreground=p["fg"],
                     arrowcolor=p["fg"])
        st.map("TCombobox", fieldbackground=[("readonly", p["entry"])], foreground=[("readonly", p["fg"])])
        self.option_add("*TCombobox*Listbox.background", p["entry"])
        self.option_add("*TCombobox*Listbox.foreground", p["fg"])
        st.configure("TEntry", fieldbackground=p["entry"], foreground=p["fg"], insertcolor=p["fg"])
        st.configure("TSpinbox", fieldbackground=p["entry"], foreground=p["fg"], arrowcolor=p["fg"])
        st.configure("TNotebook", background=p["bg"], borderwidth=0)
        st.configure("TNotebook.Tab", background=p["panel2"], foreground=p["muted"], padding=(10, 4))
        st.map("TNotebook.Tab", background=[("selected", p["panel"])], foreground=[("selected", p["fg"])])
        st.configure("Treeview", background=p["entry"], fieldbackground=p["entry"], foreground=p["fg"],
                     rowheight=20)
        st.configure("Treeview.Heading", background=p["panel2"], foreground=p["fg"])
        st.configure("TLabelframe", background=p["panel"], bordercolor=p["grid"])
        st.configure("TLabelframe.Label", background=p["panel"], foreground=p["muted"], font=f["label"])
        for w, roles in self._styled:
            try:
                w.configure(**{opt: p[key] for opt, key in roles.items()})
            except tk.TclError:
                pass
        for w in self._custom:
            try:
                if w.winfo_exists():
                    w.redraw()
            except tk.TclError:
                pass
        self._custom = [w for w in self._custom if w.winfo_exists()]
        for t in (self.events_txt, self.raw_txt):
            t.tag_configure("good", foreground=p["good"])
            t.tag_configure("warn", foreground=p["warn"])
            t.tag_configure("bad", foreground=p["bad"])
            t.tag_configure("muted", foreground=p["muted"])
            t.tag_configure("info", foreground=p["fg"])
        self._chart_dirty = True
        self._update_readouts()
        if self.settings_win is not None and self.settings_win.winfo_exists() and getattr(self, "_nav", None):
            self._settings_show(getattr(self, "_settings_page", "Rocket"))

    def set_dark(self, *_):
        self.theme = "night" if self.dark_var.get() else "day"
        self.pal = PALETTES[self.theme]
        self.apply_theme()

    def set_readout_size(self, *_):
        big, state = READOUT_SIZES.get(self.readout_var.get(), READOUT_SIZES["Medium"])
        fam = self.fonts["big"][0]
        self.fonts["big"] = (fam, big, "bold")
        self.fonts["state"] = (fam, state, "bold")
        for w in (self.alt_lbl, self.vel_lbl):
            w.configure(font=self.fonts["big"])
        self.state_lbl.configure(font=self.fonts["state"])

    def set_units(self, *_):
        self.units = self.units_var.get()
        if self.file_view is not None and self._view_text:
            self.view_lbl.configure(text=self._view_text())
        self._update_readouts()
        self._mark_dirty()

    # ------------------------------------------------------------------ layout
    def _build(self):
        f = self.fonts
        pal = lambda: self.pal
        self._custom = []
        self._gated = []

        def custom(w):
            self._custom.append(w)
            return w

        # ---------------- top bar
        top = ttk.Frame(self, padding=(10, 6))
        top.pack(side="top", fill="x")
        self.menu_btn = custom(IconButton(top, "menu", pal, self.show_main_menu, size=28))
        self.menu_btn.pack(side="left", padx=(0, 8))
        if self.icons.get(32):
            self.style(tk.Label(top, image=self.icons[32], bd=0), bg="panel").pack(side="left", padx=(0, 8))
        ttk.Label(top, text=APP_NAME, font=f["title"]).pack(side="left")
        self.profile_lbl = ttk.Label(top, text="", style="Link.TLabel", cursor="hand2")
        self.profile_lbl.pack(side="left", padx=(12, 16))
        self.profile_lbl.bind("<Button-1>", lambda e: self.open_settings("Rocket"))
        self.port_lbl = ttk.Label(top, text="Port")
        self.port_lbl.pack(side="left")
        self.port_var = tk.StringVar()
        self.port_cb = ttk.Combobox(top, textvariable=self.port_var, width=16)
        self.port_cb.pack(side="left", padx=(4, 2))
        self.port_btn = ttk.Button(top, text="Refresh", command=self.refresh_ports)
        self.port_btn.pack(side="left", padx=(0, 10))
        self.connect_btn = ttk.Button(top, text="Connect", style="Accent.TButton", command=self.toggle_connect,
                                      width=12)
        self.connect_btn.pack(side="left")
        self.link_dot = self.style(tk.Label(top, text="\u25cf", font=f["bold"]), bg="panel", fg="muted")
        self.link_dot.pack(side="left", padx=(12, 4))
        self.link_lbl = ttk.Label(top, text="Not connected", font=f["bold"])
        self.link_lbl.pack(side="left")
        self.progress_lbl = ttk.Label(top, text="", style="Muted.TLabel")
        self.progress_lbl.pack(side="left", padx=(12, 0))
        self.log_path = None          # current session CSV, shown in Settings > Paths and info
        self.log_error = None

        self.main_menu = tk.Menu(self, tearoff=0)
        self.main_menu.add_command(label="Update from repo...", command=self.open_updater)
        self.main_menu.add_command(label="Settings", command=lambda: self.open_settings("Rocket"))
        self.main_menu.add_command(label="Paths and info", command=lambda: self.open_settings("Paths and info"))
        self.main_menu.add_separator()
        self.main_menu.add_command(label="Open flight log...", command=self.open_flight_log)
        self.main_menu.add_command(label="Open logs folder", command=self.open_logs_folder)

        # ---------------- body: [rail] [left | center | right] [rail]
        body = ttk.Frame(self, style="Bg.TFrame", padding=(8, 4, 8, 8))
        body.pack(side="top", fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        self.rail_left = custom(Rail(body, "left", "TELEMETRY", pal, lambda: self.left_var.set(True)))
        self.rail_left.grid(row=0, column=0, sticky="ns", padx=(0, 6))
        self.rail_right = custom(Rail(body, "right", "CONTROLS AND LOG", pal, lambda: self.right_var.set(True)))
        self.rail_right.grid(row=0, column=2, sticky="ns", padx=(6, 0))
        self.hpane = self.style(tk.PanedWindow(body, orient="horizontal", sashwidth=8, bd=0, sashrelief="flat",
                                               opaqueresize=True, showhandle=False), bg="bg")
        self.hpane.grid(row=0, column=1, sticky="nsew")

        # ---- left: readouts
        left = self.left = ttk.Frame(self.hpane, padding=(12, 8, 12, 12))
        left.columnconfigure(0, weight=1)
        hdr = ttk.Frame(left)
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(hdr, text="TELEMETRY", style="Muted.TLabel", font=f["label"]).pack(side="left")
        custom(IconButton(hdr, "left", pal, lambda: self.left_var.set(False))).pack(side="right")
        self.state_lbl = self.style(tk.Label(left, text="NO DATA", font=f["state"], pady=6),
                                    bg="panel2", fg="muted")
        self.state_lbl.grid(row=1, column=0, sticky="ew")
        r = 2
        self.alt_lbl, self.alt_sub = self._big_readout(left, r, "ALTITUDE AGL"); r += 1
        self.vel_lbl, self.vel_sub = self._big_readout(left, r, "VERTICAL VELOCITY"); r += 1
        grid = ttk.Frame(left)
        grid.grid(row=r, column=0, sticky="ew", pady=(6, 4)); r += 1
        grid.columnconfigure(1, weight=1)
        self.small = {}
        for i, key in enumerate(["Flight time", "Battery", "Signal", "Packets", "Last packet", "Last event"]):
            ttk.Label(grid, text=key, style="Muted.TLabel").grid(row=i, column=0, sticky="w", pady=1)
            lbl = self.style(tk.Label(grid, text="-", font=f["bold"], anchor="e"), bg="panel", fg="fg")
            lbl.grid(row=i, column=1, sticky="e", pady=1)
            self.small[key] = lbl
        btns = ttk.Frame(left)
        btns.grid(row=r, column=0, sticky="ew", pady=(4, 0)); r += 1
        ttk.Button(btns, text="Reset max", command=self.reset_max).pack(side="left")
        ttk.Button(btns, text="Clear graph", command=self.clear_graph).pack(side="left", padx=4)
        self.notes_lbl = ttk.Label(left, text="", style="Muted.TLabel", justify="left")
        self.notes_lbl.grid(row=r, column=0, sticky="new", pady=(10, 0)); r += 1
        left.bind("<Configure>", lambda e: self.notes_lbl.configure(wraplength=max(120, e.width - 30)))

        # ---- center: charts
        center = self.center = ttk.Frame(self.hpane, padding=(8, 6))
        center.columnconfigure(0, weight=1)
        center.rowconfigure(1, weight=1)
        bar = ttk.Frame(center)
        bar.grid(row=0, column=0, sticky="ew")
        self.window_var = tk.StringVar(value=self.settings.get("window", "Last 2 min"))
        ttk.Combobox(bar, textvariable=self.window_var, state="readonly", width=12,
                     values=[w[0] for w in WINDOWS]).pack(side="left")
        ttk.Button(bar, text="Open flight log...", command=self.open_flight_log).pack(side="left", padx=6)
        self.live_view_btn = ttk.Button(bar, text="Back to live", command=self.close_file_view)
        self.view_lbl = ttk.Label(bar, text="", style="Muted.TLabel")
        self.view_lbl.pack(side="left", padx=4)
        self.vpane = self.style(tk.PanedWindow(center, orient="vertical", sashwidth=8, bd=0, sashrelief="flat",
                                               opaqueresize=True), bg="panel")
        self.vpane.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        self.alt_chart = self.style(Chart(self.vpane, "Altitude"), bg="panel")
        self.vel_chart = self.style(Chart(self.vpane, "Vertical velocity"), bg="panel")
        for c in (self.alt_chart, self.vel_chart):
            c.bind("<Configure>", lambda e: self._mark_dirty())

        # ---- right: controls on top, events / raw / fields below
        right = self.right = ttk.Frame(self.hpane, style="Bg.TFrame")
        right.columnconfigure(0, weight=1)

        def bar(row, title, cmd, collapse_panel=False):
            fr = ttk.Frame(right, padding=(6, 4))
            fr.grid(row=row, column=0, sticky="ew", pady=(0 if row == 0 else 6, 0))
            if collapse_panel:
                custom(IconButton(fr, "right", pal, lambda: self.right_var.set(False))).pack(side="left")
            lbl = ttk.Label(fr, text=title, style="Muted.TLabel", font=f["label"], cursor="hand2")
            lbl.pack(side="left", padx=6)
            btn = custom(IconButton(fr, "up", pal, cmd))
            btn.pack(side="right")
            for w in (fr, lbl):
                w.bind("<Button-1>", lambda e: cmd())
            return btn
        self.ctx_btn = bar(0, "CONTROLS", self.toggle_ctx, collapse_panel=True)
        self.ctx = ttk.Frame(right, style="Bg.TFrame")
        self.ctx.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        self._build_v2_panel()
        self._build_bridge_panel()
        self._build_sim_panel()
        self.log_btn = bar(2, "LOG", self.toggle_log)
        nb = self.log_nb = ttk.Notebook(right)
        nb.grid(row=3, column=0, sticky="nsew", pady=(4, 0))
        ev, raw, fl = ttk.Frame(nb), ttk.Frame(nb), ttk.Frame(nb)
        nb.add(ev, text="Events")
        nb.add(raw, text="Raw")
        nb.add(fl, text="All fields")
        self.events_txt = self._text(ev)
        self.raw_txt = self._text(raw)
        tvf = ttk.Frame(fl)
        tvf.pack(fill="both", expand=True)
        self.fields_tv = ttk.Treeview(tvf, columns=("field", "value"), show="headings", height=20)
        self.fields_tv.heading("field", text="Field", anchor="w")
        self.fields_tv.heading("value", text="Value", anchor="w")
        self.fields_tv.column("field", width=150, minwidth=80, stretch=True, anchor="w")
        self.fields_tv.column("value", width=150, minwidth=60, stretch=True, anchor="w")
        tsb = ttk.Scrollbar(tvf, command=self.fields_tv.yview)
        self.fields_tv.configure(yscrollcommand=tsb.set)
        tsb.pack(side="right", fill="y")
        self.fields_tv.pack(side="left", fill="both", expand=True)
        self.fields_tv.bind("<Configure>", self._fit_fields)

        self.apply_layout()
        self._set_controls_ready(False)

    def _fit_fields(self, e):
        w = max(140, e.width - 4)
        self.fields_tv.column("field", width=int(w * 0.52))
        self.fields_tv.column("value", width=w - int(w * 0.52))

    def toggle_log(self):
        self.layout["log"] = not self.layout.get("log", True)
        self._show_log()

    def _show_log(self):
        if self.layout.get("log", True):
            self.log_nb.grid()
            self.log_btn.set_kind("up")
        else:
            self.log_nb.grid_remove()
            self.log_btn.set_kind("down")
        self._fill_sections()

    def _fill_sections(self):
        """Like VS Code: the open section takes the free height, collapsed bars sit at the
        bottom. The log gets the space when open; otherwise the controls do."""
        log_open = self.layout.get("log", True)
        ctx_open = self.layout.get("ctx", True)
        self.right.rowconfigure(3, weight=1 if log_open else 0)
        self.right.rowconfigure(1, weight=1 if not log_open else 0)
        fill = ctx_open and not log_open
        for panel in (self.v2_panel, self.bridge_panel, self.sim_panel):
            if panel.winfo_manager():
                panel.pack_configure(fill="both" if fill else "x", expand=fill)

    def toggle_ctx(self):
        self.layout["ctx"] = not self.layout.get("ctx", True)
        self._show_ctx()

    def _show_ctx(self):
        if self.layout.get("ctx", True):
            self.ctx.grid()
            self.ctx_btn.set_kind("up")
        else:
            self.ctx.grid_remove()
            self.ctx_btn.set_kind("down")
        if hasattr(self, "log_nb"):
            self._fill_sections()

    def _capture_layout(self):
        panes = [str(p) for p in self.hpane.panes()]
        if str(self.left) in panes and self.left.winfo_width() > 60:
            self.layout["left_w"] = self.left.winfo_width()
        if str(self.right) in panes and self.right.winfo_width() > 60:
            self.layout["right_w"] = self.right.winfo_width()
        if str(self.vel_chart) in [str(p) for p in self.vpane.panes()]:
            h = self.vpane.winfo_height()
            if h > 100:
                try:
                    self.layout["vel_frac"] = min(0.85, max(0.15, self.vpane.sash_coord(0)[1] / h))
                except tk.TclError:
                    pass

    def apply_layout(self, *_):
        if getattr(self, "_layout_busy", False):
            return
        self._layout_busy = True
        try:
            if self.hpane.panes():
                self._capture_layout()
            L = self.layout
            L["left"], L["right"], L["vel"] = self.left_var.get(), self.right_var.get(), self.vel_var.get()
            for p in self.hpane.panes():
                self.hpane.forget(p)
            if L["left"]:
                self.hpane.add(self.left, minsize=250, width=L["left_w"], stretch="never")
                self.rail_left.grid_remove()
            else:
                self.rail_left.grid()
            self.hpane.add(self.center, minsize=360, stretch="always")
            if L["right"]:
                self.hpane.add(self.right, minsize=290, width=L["right_w"], stretch="never")
                self.rail_right.grid_remove()
            else:
                self.rail_right.grid()
            for p in self.vpane.panes():
                self.vpane.forget(p)
            self.vpane.add(self.alt_chart, minsize=120, stretch="always")
            if L["vel"]:
                self.vpane.add(self.vel_chart, minsize=100, stretch="always")
                self.after(50, self._place_vel_sash)
            self._show_ctx()
            self._show_log()
            self._mark_dirty()
        finally:
            self._layout_busy = False

    def _place_vel_sash(self):
        h = self.vpane.winfo_height()
        if h > 100 and len(self.vpane.panes()) == 2:
            try:
                self.vpane.sash_place(0, 0, int(h * self.layout.get("vel_frac", 0.5)))
            except tk.TclError:
                pass

    def reset_layout(self):
        self.layout = dict(DEFAULT_LAYOUT)
        self._layout_busy = True
        for var in (self.left_var, self.right_var, self.vel_var):
            var.set(True)
        self._layout_busy = False
        for p in self.hpane.panes():
            self.hpane.forget(p)
        self.apply_layout()
        self.log_event("Layout reset")

    def _big_readout(self, parent, row, title):
        fr = ttk.Frame(parent)
        fr.grid(row=row, column=0, sticky="ew", pady=(8, 0))
        ttk.Label(fr, text=title, style="Muted.TLabel", font=self.fonts["label"]).pack(anchor="w")
        big = self.style(tk.Label(fr, text="-", font=self.fonts["big"], anchor="w"), bg="panel", fg="fg")
        big.pack(anchor="w", fill="x")
        sub = ttk.Label(fr, text="", style="Muted.TLabel")
        sub.pack(anchor="w")
        return big, sub

    def _text(self, parent):
        fr = ttk.Frame(parent)
        fr.pack(fill="both", expand=True)
        t = self.style(tk.Text(fr, wrap="word", font=self.fonts["mono"], height=10, width=30, relief="flat",
                               padx=6, pady=4, state="disabled"),
                       bg="entry", fg="fg", insertbackground="fg")
        sb = ttk.Scrollbar(fr, command=lambda *a: (t.yview(*a), self._check_follow(t)))
        t.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        t.pack(side="left", fill="both", expand=True)
        self._follow[str(t)] = True
        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>", "<KeyRelease>"):
            t.bind(ev, lambda e, t=t: t.after_idle(self._check_follow, t), add="+")
        return t

    def _check_follow(self, t):
        """Keep scrolling to new lines unless you scrolled up to read something."""
        self._follow[str(t)] = t.yview()[1] >= 0.999

    def _append(self, t, parts):
        t.configure(state="normal")
        for text, tag in parts:
            t.insert("end", text, tag)
        t.configure(state="disabled")
        if self._follow.get(str(t), True):
            t.see("end")
            t.after_idle(lambda: t.yview_moveto(1.0))   # line heights settle after wrapping

    def _placeholder(self, outer, text):
        """'Not connected' note shown in a control box until its link is up."""
        fr = ttk.Frame(outer)
        dot = self.style(tk.Label(fr, text="\u25cf", font=self.fonts["bold"]), bg="panel", fg="muted")
        dot.pack(side="left", padx=(0, 6))
        col = ttk.Frame(fr)
        col.pack(side="left", fill="x", expand=True)
        ttk.Label(col, text="Not connected", font=self.fonts["bold"]).pack(anchor="w")
        lbl = ttk.Label(col, text=text + " Press Connect.", style="Muted.TLabel", justify="left")
        lbl.pack(anchor="w")
        outer.bind("<Configure>", lambda e: lbl.configure(wraplength=max(120, e.width - 50)), add="+")
        return fr

    def _set_controls_ready(self, ready):
        for body, note in self._gated:
            if ready:
                note.grid_remove()
                body.grid(row=0, column=0, sticky="ew")
            else:
                body.grid_remove()
                note.grid(row=0, column=0, sticky="ew", pady=4)
        self._controls_ready = ready

    def _build_v2_panel(self):
        outer = self.v2_panel = ttk.LabelFrame(self.ctx, text="V2 rocket controls", padding=6)
        outer.columnconfigure(0, weight=1)
        p = ttk.Frame(outer)
        self._gated.append((p, self._placeholder(outer, "Rocket controls appear once the rocket is connected.")))
        for c in range(6):
            p.columnconfigure(c, weight=1)

        def b(text, cmd, r, c, span=2, style="TButton"):
            w = ttk.Button(p, text=text, command=cmd, style=style)
            w.grid(row=r, column=c, columnspan=span, sticky="ew", padx=2, pady=2)
            return w
        b("Status", lambda: self.v2("command", "S"), 0, 0)
        self.live_btn = b("Live: off", self.v2_toggle_live, 0, 2)
        b("Pad check", lambda: self.v2("pad_check"), 0, 4)
        b("ARM", lambda: self.v2("arm"), 1, 0, 4, "Arm.TButton")
        b("Disarm", lambda: self.v2("command", "D"), 1, 4, 2, "Disarm.TButton")
        b("Lock", lambda: self.v2("command", "L"), 2, 0)
        b("Eject", self.v2_eject, 2, 2)
        b("Free", lambda: self.v2("command", "F"), 2, 4)
        b("Test mode", lambda: self.v2("toggle_test"), 3, 0, 3)
        b("Reboot rocket", lambda: self.v2("reboot"), 3, 3, 3)
        self.drop_var = tk.StringVar(value="1.5")
        self.timeout_var = tk.StringVar(value="12")
        ttk.Label(p, text="Drop (ft)").grid(row=4, column=0, columnspan=3, sticky="w", padx=2)
        ttk.Entry(p, textvariable=self.drop_var, width=6).grid(row=4, column=3, sticky="ew", padx=2)
        b("Set", lambda: self.v2_param("T", self.drop_var, 0.5, 50, "drop"), 4, 4)
        ttk.Label(p, text="Timeout (s)").grid(row=5, column=0, columnspan=3, sticky="w", padx=2)
        ttk.Entry(p, textvariable=self.timeout_var, width=6).grid(row=5, column=3, sticky="ew", padx=2)
        b("Set", lambda: self.v2_param("O", self.timeout_var, 1, 120, "timeout"), 5, 4)
        self.v2_info_lbl = ttk.Label(p, text="Servo: ?  |  Loop ?  Baro ?  IMU ?", style="Muted.TLabel")
        self.v2_info_lbl.grid(row=6, column=0, columnspan=6, sticky="w", padx=2, pady=(2, 2))
        ttk.Label(p, text="Update passcode").grid(row=7, column=0, columnspan=6, sticky="w", padx=2,
                                                  pady=(4, 0))
        self.pass_var = tk.StringVar(value=self.settings.get("update_pass", "changeme123"))
        pe = ttk.Entry(p, textvariable=self.pass_var, show="*", width=10)
        pe.grid(row=8, column=0, columnspan=5, sticky="ew", padx=2)

        def toggle_pass():
            hidden = pe.cget("show") == "*"
            pe.configure(show="" if hidden else "*")
            eye.set_kind("eye_off" if hidden else "eye")
        eye = IconButton(p, "eye", lambda: self.pal, toggle_pass)
        self._custom.append(eye)
        eye.grid(row=8, column=5, sticky="w", padx=2)
        b("Update files...", self.v2_update, 9, 0, 3)
        b("Rollback", lambda: self.v2("rollback"), 9, 3, 3)

    def _build_bridge_panel(self):
        outer = self.bridge_panel = ttk.LabelFrame(self.ctx, text="LoRa bridge", padding=6)
        outer.columnconfigure(0, weight=1)
        p = ttk.Frame(outer)
        self._gated.append((p, self._placeholder(outer, "Bridge status and uplink appear once the bridge is connected.")))
        p.columnconfigure(1, weight=1)
        self.bridge_lbl = ttk.Label(p, text="Bridge: no heartbeat yet", style="Muted.TLabel")
        self.bridge_lbl.grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(p, text="Uplink to addr").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.tx_addr = tk.StringVar(value="1")
        ttk.Spinbox(p, from_=0, to=255, textvariable=self.tx_addr, width=5).grid(row=1, column=1, sticky="w",
                                                                              pady=(6, 0))
        self.tx_var = tk.StringVar()
        ent = ttk.Entry(p, textvariable=self.tx_var)
        ent.grid(row=2, column=0, columnspan=2, sticky="ew", pady=2)
        ent.bind("<Return>", lambda e: self.send_uplink())
        ttk.Button(p, text="Send", command=self.send_uplink).grid(row=2, column=2, padx=2)
        note = ttk.Label(p, text="V3 firmware does not listen for uplink yet; this is for later rockets.",
                         style="Muted.TLabel")
        note.grid(row=3, column=0, columnspan=3, sticky="w")
        p.bind("<Configure>", lambda e: (note.configure(wraplength=max(120, e.width - 20)),
                                         self.bridge_lbl.configure(wraplength=max(120, e.width - 20))))

    def _build_sim_panel(self):
        outer = self.sim_panel = ttk.LabelFrame(self.ctx, text="Simulator", padding=6)
        outer.columnconfigure(0, weight=1)
        p = ttk.Frame(outer)
        self._gated.append((p, self._placeholder(outer, "Launch appears once the simulator is running.")))
        ttk.Button(p, text="Launch", style="Danger.TButton", command=self.sim_launch).pack(side="left", fill="x",
                                                                                          expand=True, padx=2)
        ttk.Button(p, text="Restart", command=self.sim_restart).pack(side="left", fill="x", expand=True, padx=2)

    # ------------------------------------------------------------------ settings window
    def show_main_menu(self):
        p = self.pal
        self.main_menu.configure(bg=p["panel2"], fg=p["fg"], activebackground=p["accent"],
                                 activeforeground="#ffffff", bd=0, font=self.fonts["norm"])
        x = self.menu_btn.winfo_rootx()
        y = self.menu_btn.winfo_rooty() + self.menu_btn.winfo_height() + 2
        try:
            self.main_menu.tk_popup(x, y)
        finally:
            self.main_menu.grab_release()

    SETTINGS_PAGES = ("Rocket", "Display", "Layout", "Updates", "Paths and info")

    def open_settings(self, page="Rocket"):
        if self.settings_win is not None and self.settings_win.winfo_exists():
            self._settings_show(page)
            self.settings_win.deiconify()
            self.settings_win.lift()
            self.settings_win.focus_force()
            return
        f = self.fonts
        pal = lambda: self.pal
        win = self.settings_win = tk.Toplevel(self)
        win.title("Settings")
        win.transient(self)
        win.geometry("700x470")
        win.minsize(620, 420)
        self.style(win, bg="bg")
        win.configure(bg=self.pal["bg"])
        win.columnconfigure(1, weight=1)
        win.rowconfigure(0, weight=1)

        # sidebar
        side = ttk.Frame(win, padding=(10, 14))
        side.grid(row=0, column=0, sticky="ns")
        if self.icons.get(48):
            self.style(tk.Label(side, image=self.icons[48], bd=0), bg="panel").pack(anchor="w", pady=(0, 12))
        self._nav = {}
        for name in self.SETTINGS_PAGES:
            lbl = self.style(tk.Label(side, text=name, anchor="w", padx=12, pady=7, cursor="hand2",
                                      font=f["norm"], width=14), bg="panel", fg="fg")
            lbl.pack(fill="x", pady=1)
            lbl.bind("<Button-1>", lambda e, n=name: self._settings_show(n))
            self._nav[name] = lbl
        ttk.Label(side, text="Version " + VERSION, style="Muted.TLabel").pack(side="bottom", anchor="w")

        # pages
        holder = ttk.Frame(win, style="Bg.TFrame")
        holder.grid(row=0, column=1, sticky="nsew", padx=(1, 0))
        holder.columnconfigure(0, weight=1)
        holder.rowconfigure(0, weight=1)
        self._pages = {}

        def page_frame(name):
            fr = ttk.Frame(holder, padding=(22, 16))
            fr.grid(row=0, column=0, sticky="nsew")
            fr.columnconfigure(1, weight=1)
            ttk.Label(fr, text=name, font=f["title"]).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 12))
            self._pages[name] = fr
            return fr

        def toggle_row(fr, row, text, var):
            ttk.Label(fr, text=text).grid(row=row, column=0, columnspan=2, sticky="w", pady=4)
            t = ToggleSwitch(fr, var, pal)
            self._custom.append(t)
            t.grid(row=row, column=2, sticky="e", pady=4)

        def combo_row(fr, row, text, var, values):
            ttk.Label(fr, text=text).grid(row=row, column=0, columnspan=2, sticky="w", pady=4)
            ttk.Combobox(fr, textvariable=var, state="readonly", width=12, values=values).grid(
                row=row, column=2, sticky="e", pady=4)

        # Rocket
        fr = page_frame("Rocket")
        ttk.Label(fr, text="Profile").grid(row=1, column=0, sticky="w", pady=4)
        self.set_profile_cb = ttk.Combobox(fr, state="readonly", values=[p["name"] for p in self.profiles])
        self.set_profile_cb.grid(row=1, column=1, columnspan=2, sticky="ew", pady=4, padx=(10, 0))
        self.set_profile_cb.bind("<<ComboboxSelected>>",
                                 lambda e: self._select_profile_name(self.set_profile_cb.get()))
        self.set_notes = ttk.Label(fr, text="", style="Muted.TLabel", justify="left", wraplength=420)
        self.set_notes.grid(row=2, column=0, columnspan=3, sticky="w", pady=(8, 0))
        self._refresh_settings_profile()

        # Display
        fr = page_frame("Display")
        ttk.Label(fr, text="Units").grid(row=1, column=0, sticky="w", pady=4)
        ub = ttk.Frame(fr)
        ub.grid(row=1, column=2, sticky="e")
        ttk.Radiobutton(ub, text="Meters", value="m", variable=self.units_var).pack(side="left", padx=(0, 8))
        ttk.Radiobutton(ub, text="Feet", value="ft", variable=self.units_var).pack(side="left")
        ttk.Label(fr, text="Theme").grid(row=2, column=0, sticky="w", pady=4)
        th = ttk.Frame(fr)
        th.grid(row=2, column=2, sticky="e", pady=4)
        lt = ttk.Label(th, text="Light", cursor="hand2")
        lt.pack(side="left", padx=(0, 6))
        lt.bind("<Button-1>", lambda e: self.dark_var.set(False))
        sw = ToggleSwitch(th, self.dark_var, pal)
        self._custom.append(sw)
        sw.pack(side="left")
        dk = ttk.Label(th, text="Dark", cursor="hand2")
        dk.pack(side="left", padx=(6, 0))
        dk.bind("<Button-1>", lambda e: self.dark_var.set(True))
        combo_row(fr, 3, "Altitude / velocity text size", self.readout_var, list(READOUT_SIZES))
        combo_row(fr, 4, "ARM button color (V2)", self.arm_color_var, list(ARM_COLORS))
        combo_row(fr, 5, "Disarm button color (V2)", self.disarm_color_var, list(DISARM_COLORS))
        combo_row(fr, 6, "Graph time window", self.window_var, [w[0] for w in WINDOWS])
        toggle_row(fr, 7, "Sound (arming, pad check, alarms)", self.sound_var)
        ttk.Button(fr, text="Test sounds", command=self.test_sounds).grid(row=8, column=2, sticky="e", pady=4)

        # Layout
        fr = page_frame("Layout")
        toggle_row(fr, 1, "Telemetry panel (left)", self.left_var)
        toggle_row(fr, 2, "Controls and log panel (right)", self.right_var)
        toggle_row(fr, 3, "Velocity graph", self.vel_var)
        ttk.Label(fr, text="Drag the gaps between panels or graphs to resize them. Collapse the "
                           "CONTROLS and LOG sections with their arrows.", style="Muted.TLabel",
                  wraplength=420, justify="left").grid(row=4, column=0, columnspan=3, sticky="w", pady=(10, 4))
        ttk.Button(fr, text="Reset layout", command=self.reset_layout).grid(row=5, column=0, sticky="w", pady=4)

        # Updates
        fr = page_frame("Updates")
        launcher = sys.modules.get("rgs_launcher")
        ttk.Label(fr, text=launcher.describe_current() if launcher else "Code: source files (no .exe launcher)",
                  wraplength=420, justify="left").grid(row=1, column=0, columnspan=3, sticky="w", pady=4)
        ttk.Label(fr, text="Fetch the newest ground station code from the GitHub repo. The old code is kept "
                           "so you can restore it.", style="Muted.TLabel", wraplength=420,
                  justify="left").grid(row=2, column=0, columnspan=3, sticky="w", pady=4)
        ttk.Button(fr, text="Update from repo...", style="Accent.TButton",
                   command=self.open_updater).grid(row=3, column=0, sticky="w", pady=8)

        # Paths and info
        fr = page_frame("Paths and info")
        self._path_vars = {}
        for i, key in enumerate(("Session log", "Logs folder", "App folder", "Settings file", "Code folder")):
            ttk.Label(fr, text=key).grid(row=i + 1, column=0, sticky="w", pady=3)
            var = tk.StringVar()
            ttk.Entry(fr, textvariable=var, state="readonly").grid(row=i + 1, column=1, columnspan=2,
                                                                    sticky="ew", pady=3, padx=(10, 0))
            self._path_vars[key] = var
        self.code_info_lbl = ttk.Label(fr, text="", style="Muted.TLabel", wraplength=420, justify="left")
        self.code_info_lbl.grid(row=6, column=0, columnspan=3, sticky="w", pady=(10, 4))
        pb = ttk.Frame(fr)
        pb.grid(row=7, column=0, columnspan=3, sticky="w", pady=6)
        ttk.Button(pb, text="Open logs folder", command=self.open_logs_folder).pack(side="left")
        ttk.Button(pb, text="Open app folder", command=lambda: self._open_folder(gs_core.app_dir())).pack(
            side="left", padx=6)

        ttk.Button(holder, text="Close", command=win.destroy).grid(row=1, column=0, sticky="e", padx=16, pady=12)
        self.apply_theme()
        self._settings_show(page)

    def _settings_show(self, page):
        if page not in self._pages:
            page = "Rocket"
        self._pages[page].tkraise()
        for name, lbl in self._nav.items():
            on = name == page
            lbl.configure(bg=self.pal["accent"] if on else self.pal["panel"],
                          fg="#ffffff" if on else self.pal["fg"])
        self._settings_page = page
        if page == "Paths and info":
            self._refresh_paths()

    def _refresh_paths(self):
        if not getattr(self, "_path_vars", None) or not self.settings_win or not self.settings_win.winfo_exists():
            return
        app = gs_core.app_dir()
        self._path_vars["Session log"].set(self.log_path or ("Not logging: " + self.log_error if self.log_error
                                                             else "Not logging (connect to start a log)"))
        self._path_vars["Logs folder"].set(os.path.join(app, "logs"))
        self._path_vars["App folder"].set(app)
        self._path_vars["Settings file"].set(self.settings_path)
        self._path_vars["Code folder"].set(os.path.dirname(os.path.abspath(__file__)))
        launcher = sys.modules.get("rgs_launcher")
        info = launcher.describe_current() if launcher else "Code: source files"
        if launcher:
            info += "\nLauncher {}".format(launcher.LAUNCHER_VERSION)
        self.code_info_lbl.configure(text="{}\nApp version {}".format(info, VERSION))

    def test_sounds(self):
        if sys.platform != "win32":
            messagebox.showinfo(APP_NAME, "Sounds play on Windows only.")
            return
        for i, name in enumerate(("armed", "disarmed", "fail", "alarm")):
            self.after(i * 1200, lambda n=name: self.sounds.play(n))

    def _refresh_settings_profile(self):
        if self.settings_win is None or not self.settings_win.winfo_exists():
            return
        self.set_profile_cb.set(self.profile["name"] if self.profile else "")
        self.set_profile_cb.configure(state="disabled" if self.link is not None else "readonly")
        note = self.profile.get("notes", "") if self.profile else ""
        if self.link is not None:
            note = "Disconnect to change the profile.\n\n" + note
        self.set_notes.configure(text=note)

    def open_logs_folder(self):
        path = os.path.join(gs_core.app_dir(), "logs")
        os.makedirs(path, exist_ok=True)
        self._open_folder(path)

    def _open_folder(self, path):
        try:
            if sys.platform == "win32":
                os.startfile(path)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
        except Exception as e:
            messagebox.showinfo(APP_NAME, "Folder:\n{}\n\n({})".format(path, e))

    # ------------------------------------------------------------------ profiles / ports
    def _select_profile_name(self, name):
        for p in self.profiles:
            if p["name"] == name:
                self._select_profile(p["id"])
                return

    def _select_profile(self, pid):
        prof = next((p for p in self.profiles if p["id"] == pid), self.profiles[0])
        if self.link is not None and self.profile is not None and prof["id"] != self.profile["id"]:
            self.disconnect()
        self.profile = prof
        name = prof["name"]
        self.profile_lbl.configure(text=(name if len(name) <= 32 else name[:30].rstrip() + "..."))
        self._refresh_settings_profile()
        for w in (self.v2_panel, self.bridge_panel, self.sim_panel):
            w.pack_forget()
        link = prof["link"]
        if link == "ble_rocketv2":
            self.v2_panel.pack(fill="x")
        elif link == "serial_bridge":
            self.bridge_panel.pack(fill="x")
        elif link == "sim":
            self.sim_panel.pack(fill="x")
        if hasattr(self, "log_nb"):
            self._fill_sections()
        self.notes_lbl.configure(text=prof.get("notes", ""))
        needs_port = link in ("serial_bridge", "serial")
        state = "normal" if needs_port else "disabled"
        self.port_cb.configure(state=state)
        self.port_btn.configure(state=state)

    def refresh_ports(self):
        ports = list_serial_ports()
        labels = [p[1] for p in ports]
        self.port_cb.configure(values=labels)
        want = self.port_var.get().split(" - ")[0] or self.settings.get("port", "")
        pick = next((p[1] for p in ports if p[0] == want), None)
        if pick is None:
            pick = next((p[1] for p in ports if p[2]), labels[0] if labels else "")
        self.port_var.set(pick)

    # ------------------------------------------------------------------ connect
    def toggle_connect(self):
        if self.link is None:
            self.connect()
        else:
            self.disconnect()

    def connect(self):
        prof = self.profile
        link = prof["link"]
        try:
            if link in ("serial_bridge", "serial"):
                port = self.port_var.get().split(" - ")[0].strip()
                if not port:
                    messagebox.showwarning(APP_NAME, "No serial port selected. Plug in the board and press Refresh.")
                    return
                try:
                    import serial  # noqa: F401
                except ImportError:
                    messagebox.showerror(APP_NAME, "pyserial is not installed.\n\nRun: pip install -r requirements.txt")
                    return
                self.link = SerialLink(self.q, prof, port, bridge=(link == "serial_bridge"))
            elif link == "udp":
                self.link = UdpLink(self.q, prof)
            elif link == "sim":
                self.link = SimLink(self.q, prof)
            elif link == "ble_rocketv2":
                try:
                    import bleak  # noqa: F401
                except ImportError:
                    messagebox.showerror(APP_NAME, "bleak is not installed.\n\nRun: pip install -r requirements.txt")
                    return
                self.link = BleV2Link(self.q, prof, self.ask_from_thread)
                self.link.client.update_pass = self.pass_var.get()
            else:
                messagebox.showerror(APP_NAME, "Unknown link type '{}' in profile".format(link))
                return
        except Exception as e:
            messagebox.showerror(APP_NAME, "Could not start link: {}".format(e))
            self.link = None
            return
        self.model.reset()
        self._alerts.clear()
        self._live_on = False
        self.file_view = None
        self._hide_file_view_ui()
        try:
            self.logger = SessionLogger(prof["id"])
            self.log_path, self.log_error = self.logger.csv_path, None
            self._refresh_paths()
        except OSError as e:
            self.logger = None
            self.log_path, self.log_error = None, str(e)
            self.log_event("Cannot create log file: {}".format(e), "bad")
        self.log_event("Connecting: " + prof["name"])
        self.link.start()
        self.connect_btn.configure(text="Disconnect", style="TButton")
        self._refresh_settings_profile()
        self._mark_dirty()

    def disconnect(self):
        link, self.link = self.link, None
        if link is not None:
            threading.Thread(target=link.stop, daemon=True).start()
        if self.logger is not None:
            self.log_event("Session saved: " + self.logger.csv_path)
            self.logger.close()
            self.logger = None
            self.log_path = None
            self._refresh_paths()
        self.connect_btn.configure(text="Connect", style="Accent.TButton")
        self._refresh_settings_profile()
        self._set_link("Not connected", "idle")
        self.live_btn.configure(text="Live: off")

    def _set_link(self, text, level):
        color = {"good": "good", "bad": "bad", "busy": "warn", "idle": "muted"}.get(level, "muted")
        self.link_dot.configure(fg=self.pal[color])
        self._styled = [(w, r) for w, r in self._styled if w is not self.link_dot]
        self.style(self.link_dot, bg="panel", fg=color)
        self.link_lbl.configure(text=text)
        # once shown, controls stay up through a drop or reconnect scan (the next
        # command reconnects); they hide again on Disconnect
        was = getattr(self, "_controls_ready", False)
        self._set_controls_ready(self.link is not None and
                                 (level == "good" or (was and level in ("bad", "busy"))))

    # ------------------------------------------------------------------ V2 actions
    def v2(self, action, *args):
        if self.link is None or not isinstance(self.link, BleV2Link):
            messagebox.showinfo(APP_NAME, "Connect to the V2 rocket first.")
            return
        c = self.link.client
        c.update_pass = self.pass_var.get()
        self.link.submit(getattr(c, action)(*args))

    def v2_toggle_live(self):
        if self.link is None or not isinstance(self.link, BleV2Link):
            messagebox.showinfo(APP_NAME, "Connect to the V2 rocket first.")
            return
        self.link.submit(self.link.client.set_live(not self.link.client.live))

    def v2_eject(self):
        if messagebox.askyesno(APP_NAME, "Eject servo now?"):
            self.v2("command", "E")

    def v2_param(self, letter, var, lo, hi, label):
        try:
            val = float(var.get())
        except ValueError:
            messagebox.showwarning(APP_NAME, "{} must be a number".format(label))
            return
        if not lo <= val <= hi:
            messagebox.showwarning(APP_NAME, "{} must be between {} and {}".format(label, lo, hi))
            return
        self.v2("set_param", letter, val, lo, hi, label)

    def v2_update(self):
        paths = filedialog.askopenfilenames(title="Pick rocket .py files to upload (not main.py / updater.py)",
                                            filetypes=[("Python files", "*.py")])
        if paths:
            self.v2("update", list(paths))

    def ask_from_thread(self, kind, title, text):
        holder = {"ev": threading.Event(), "ans": None}
        self.q.put(("ask", kind, title, text, holder))
        holder["ev"].wait()
        return holder["ans"]

    # ------------------------------------------------------------------ other actions
    def send_uplink(self):
        text = self.tx_var.get().strip()
        if not text or self.link is None:
            return
        try:
            addr = int(self.tx_addr.get())
        except ValueError:
            addr = 1
        self.link.send_line("TX {} {}".format(addr, text))
        self.tx_var.set("")

    def sim_launch(self):
        if isinstance(self.link, SimLink):
            self.link.launch()
        else:
            messagebox.showinfo(APP_NAME, "Connect to the simulator first.")

    def sim_restart(self):
        if isinstance(self.link, SimLink):
            self.disconnect()
            self.after(300, self.connect)

    def reset_max(self):
        self.model.reset_max()
        self._update_readouts()

    def clear_graph(self):
        for d in (self.model.times, self.model.alts, self.model.vels):
            d.clear()
        self.model.event_marks.clear()
        self._mark_dirty()

    def open_flight_log(self):
        path = filedialog.askopenfilename(title="Open a flight log",
                                          filetypes=[("Flight logs", "*.csv *.txt"), ("All files", "*.*")])
        if not path:
            return
        try:
            data = load_flight_log(path)
        except Exception as e:
            messagebox.showerror(APP_NAME, "Could not read that log:\n{}".format(e))
            return
        self.file_view = data
        peak = max(data["alt"])
        t_peak = data["t"][data["alt"].index(peak)]
        name = os.path.basename(path)
        self._view_text = lambda: "{}: max {:.1f} {} @ {:.1f} s".format(
            name, peak * (FT_PER_M if self.units == "ft" else 1.0), self.units, t_peak)
        self.view_lbl.configure(text=self._view_text())
        self.live_view_btn.pack(side="left", padx=4, before=self.view_lbl)
        self.log_event("Opened flight log {} ({} rows)".format(os.path.basename(path), len(data["t"])))
        self._mark_dirty()

    def close_file_view(self):
        self.file_view = None
        self._hide_file_view_ui()
        self._mark_dirty()

    def _hide_file_view_ui(self):
        self.view_lbl.configure(text="")
        self.live_view_btn.pack_forget()

    # ------------------------------------------------------------------ queue handling
    def _drain(self):
        try:
            for _ in range(300):
                msg = self.q.get_nowait()
                try:
                    self._handle(msg)
                except Exception as e:  # never let one bad message kill the loop
                    self.log_event("Internal error handling {}: {}".format(msg[0], e), "bad")
        except queue.Empty:
            pass
        self.after(50, self._drain)

    def _handle(self, msg):
        kind = msg[0]
        if kind == "ask":
            _, k, title, text, holder = msg
            if k == "yesno":
                holder["ans"] = messagebox.askyesno(title, text, parent=self)
            else:
                holder["ans"] = simpledialog.askstring(title, text, parent=self)
            holder["ev"].set()
            return
        if self.link is None and kind in ("packet", "data", "link"):
            return   # late messages from a link that was just closed
        if kind == "packet":
            _, text, meta, raw = msg
            data, warn = parse_text(text, self.profile)
            if data is None:
                self.model.note_bad()
                self.add_raw(raw + ("   [{}]".format(warn) if warn else "   [not telemetry]"), "muted")
                return
            if warn:
                self.add_raw(raw + "   [" + warn + "]", "warn")
            else:
                self.add_raw(raw)
            self._ingest(data, meta, raw)
        elif kind == "data":
            _, data, meta, raw = msg
            self.add_raw(raw)
            self._ingest(data, meta, raw)
        elif kind == "log":
            self.log_event(msg[1], msg[2] if len(msg) > 2 else "info")
        elif kind == "link":
            self._set_link(msg[1], msg[2])
            if msg[2] == "bad" and self.model.packets > 0:
                self._alert("link", "LINK LOST: " + msg[1], "alarm")
            elif msg[2] == "good":
                self._clear_alert("link")
        elif kind == "sound":
            self.sound(msg[1])
        elif kind == "raw":
            self.add_raw(msg[1], "muted")
        elif kind == "bridge":
            self.bridge_lbl.configure(text="Bridge: " + msg[1])
            self.add_raw("INFO " + msg[1], "muted")
        elif kind == "v2reply":
            rep = msg[1]
            if rep["kind"] == "status":
                self.drop_var.set("{:g}".format(rep["drop_ft"]))
                self.timeout_var.set("{:g}".format(rep["timeout_s"]))
                self.v2_info["servo"] = rep["servo"]
            ok = lambda b: "OK" if b else "FAIL"
            servo = {"L": "LOCKED", "E": "EJECTED", "F": "FREE"}.get(self.v2_info.get("servo"), "?")
            self.v2_info_lbl.configure(text="Servo: {}  |  Loop {}  Baro {}  IMU {}".format(
                servo, ok(rep["loop_ok"]), ok(rep["baro_ok"]), ok(rep["imu_ok"])))
        elif kind == "live":
            self._live_on = bool(msg[1])
            self.live_btn.configure(text="Live: on" if msg[1] else "Live: off")
        elif kind == "progress":
            self.progress_lbl.configure(text=msg[1])

    def _ingest(self, data, meta, raw):
        prev_state = (self.model.state or "")
        notes = self.model.ingest(data, meta)
        self._check_alerts(prev_state, data)
        if self.logger is not None:
            try:
                self.logger.packet(self.model.now(), data, meta, raw)
            except Exception as e:
                self.log_event("Log write failed: {}".format(e), "bad")
        for n in notes:
            level = "warn" if n.startswith("EVENT") else "info"
            self.log_event(n, level)
            if n.startswith("EVENT ") and n.split()[1] in EVENT_SOUNDS:
                self.sound(EVENT_SOUNDS[n.split()[1]])
        self._update_fields()
        self._update_readouts()
        self._mark_dirty()

    # ------------------------------------------------------------------ output widgets
    def log_event(self, text, level="info"):
        t = self.events_txt
        self._append(t, [(time.strftime("%H:%M:%S") + "  ", "muted"), (text + "\n", level)])
        if int(t.index("end-1c").split(".")[0]) > 2000:
            t.configure(state="normal")
            t.delete("1.0", "200.0")
            t.configure(state="disabled")
        if self.logger is not None and level != "muted":
            self.logger.event(text)

    def add_raw(self, text, level="info"):
        t = self.raw_txt
        self._append(t, [(text + "\n", level)])
        self._raw_lines += 1
        if self._raw_lines > 600:
            t.configure(state="normal")
            t.delete("1.0", "101.0")
            t.configure(state="disabled")
            self._raw_lines -= 100

    def _update_fields(self):
        tv = self.fields_tv
        rows = dict(self.model.latest)
        if self.model.rssi is not None:
            rows["rssi_dbm"] = self.model.rssi
            rows["snr_db"] = self.model.snr
        existing = set(tv.get_children())
        for k in sorted(rows, key=lambda k: (FIELD_ORDER.index(k) if k in FIELD_ORDER else 99, k)):
            v = rows[k]
            val = "{:.3f}".format(v).rstrip("0").rstrip(".") if isinstance(v, float) else str(v)
            label = FIELD_LABELS.get(k, k)
            if k in existing:
                tv.item(k, values=(label, val))
            else:
                tv.insert("", "end", iid=k, values=(label, val))

    def _fmt_len(self, m):
        if m is None or not isinstance(m, (int, float)) or m != m:
            return "-"
        return "{:.1f}".format(m * FT_PER_M if self.units == "ft" else m)

    def _update_readouts(self):
        m = self.model
        p = self.pal
        lt = m.latest
        st = (lt.get("state") or "").strip()
        if st:
            word = st.split()[0]
            if word == "ARMED":
                color = ARM_COLORS[self.arm_color_var.get()]
            elif word == "SAFE":
                color = DISARM_COLORS[self.disarm_color_var.get()]
            else:
                color = p[STATE_COLORS.get(word, "accent")]
            self.state_lbl.configure(text=st, bg=color, fg="#ffffff")
        else:
            self.state_lbl.configure(text="NO DATA", bg=p["panel2"], fg=p["muted"])
        u = self.units
        self.alt_lbl.configure(text="{} {}".format(self._fmt_len(lt.get("alt_m")), u))
        self.alt_sub.configure(text="max {} {}".format(self._fmt_len(m.max_alt), u))
        self.vel_lbl.configure(text="{} {}/s".format(self._fmt_len(lt.get("vel_mps")), u))
        self.vel_sub.configure(text="estimated from altitude" if m.vel_derived else "")
        ft = m.flight_time()
        self.small["Flight time"].configure(
            text="-" if ft is None else "T+{:d}:{:04.1f}".format(int(ft // 60), ft % 60))
        vb, soc = lt.get("vbat_v"), lt.get("soc_pct")
        btxt = "-"
        if isinstance(vb, (int, float)):
            btxt = "{:.2f} V".format(vb) + (" / {}%".format(soc) if isinstance(soc, (int, float)) else "")
        self.small["Battery"].configure(text=btxt)
        if m.rssi is not None:
            self.small["Signal"].configure(text="{} dBm / SNR {}".format(m.rssi, m.snr))
        else:
            self.small["Signal"].configure(text="-")
        self.small["Packets"].configure(text="{} ({:.1f}/s){}".format(
            m.packets, m.packet_rate(), ", {} bad".format(m.bad_packets) if m.bad_packets else ""))
        age = m.age()
        if age is None:
            self.small["Last packet"].configure(text="-", fg=p["fg"])
        else:
            col = p["good"] if age < 3 else (p["warn"] if age < 10 else p["bad"])
            self.small["Last packet"].configure(text="{:.1f} s ago".format(age), fg=col)
        ev = m.event_marks[-1][1] if m.event_marks else "-"
        self.small["Last event"].configure(text=ev)

    def _mark_dirty(self):
        self._chart_dirty = True

    def _tick(self):
        self._watchdog()
        if self.link is not None:
            self._update_readouts()
            self._chart_dirty = True
        if self._chart_dirty:
            self._chart_dirty = False
            self._draw_charts()
        self.after(300, self._tick)

    def _draw_charts(self):
        k = FT_PER_M if self.units == "ft" else 1.0
        if self.file_view is not None:
            d = self.file_view
            xs, alts, vels, marks = d["t"], d["alt"], d["vel"], d["events"]
            x0, x1 = (xs[0], xs[-1]) if xs else (0, 1)
        else:
            m = self.model
            xs, alts, vels, marks = list(m.times), list(m.alts), list(m.vels), m.event_marks
            win = dict(WINDOWS).get(self.window_var.get(), 120)
            now = m.now()
            if win is None:
                x0 = xs[0] if xs else 0.0
                x1 = max(now, x0 + 1)
            else:
                x1 = max(now, win)
                x0 = x1 - win
        alts = [a * k for a in alts]
        vels = [v * k for v in vels]
        self.alt_chart.draw(xs, alts, x0, x1, self.pal, self.pal["alt"], self.units, marks, self.fonts)
        self.vel_chart.draw(xs, vels, x0, x1, self.pal, self.pal["vel"], self.units + "/s", marks, self.fonts,
                            labels=False)

    def sound(self, name):
        if self.sound_var.get():
            self.sounds.play(name)

    def _alert(self, key, text, sound, level="bad"):
        if key in self._alerts:
            return
        self._alerts.add(key)
        self.log_event(text, level)
        self.sound(sound)

    def _clear_alert(self, key, text=None):
        if key in self._alerts:
            self._alerts.discard(key)
            if text:
                self.log_event(text, "good")

    def _check_alerts(self, prev_state, data):
        new_state = self.model.state or ""
        if new_state.startswith("ARMED") and not prev_state.startswith("ARMED"):
            self.sound("armed")
        elif prev_state.startswith("ARMED") and new_state.startswith("SAFE"):
            self.sound("disarmed")
        vb, soc = data.get("vbat_v"), data.get("soc_pct")
        low = (isinstance(vb, (int, float)) and 0 < vb < LOW_BATT_V) or \
              (isinstance(soc, (int, float)) and 0 < soc < LOW_SOC_PCT and isinstance(vb, (int, float)) and vb > 0)
        if low:
            self._alert("battery", "Rocket battery LOW ({}{})".format(
                "{:.2f} V".format(vb) if isinstance(vb, (int, float)) else "",
                ", {}%".format(soc) if isinstance(soc, (int, float)) else ""), "alarm")
        flags = [data.get(k) for k in ("loop_ok", "baro_ok", "imu_ok")]
        if any(f == 0 for f in flags):
            names = [n for n, f in zip(("flight loop", "barometer", "IMU"), flags) if f == 0]
            self._alert("sensors", "Rocket check failing: " + ", ".join(names), "warn")
        elif all(f == 1 for f in flags):
            self._clear_alert("sensors", "Rocket sensors OK again")

    def _watchdog(self):
        """Telemetry stopped while a session is running."""
        if self.link is None or self.model.packets == 0:
            return
        if self.profile.get("link") == "ble_rocketv2" and not self._live_on:
            return                     # V2 only sends when asked
        if (self.model.state or "") == "LANDED":
            return                     # V3 stops sending after landing on purpose
        age = self.model.age()
        if age is not None and age > TELEMETRY_TIMEOUT_S:
            self._alert("telemetry", "NO TELEMETRY for {:.0f} s".format(age), "alarm")
        elif age is not None and age < 2:
            self._clear_alert("telemetry", "Telemetry back")


    def open_updater(self):
        launcher = sys.modules.get("rgs_launcher")
        if launcher is None:
            messagebox.showinfo(APP_NAME, "Updating from a repo works in RocketGroundStation.exe, "
                                          "or when started with: python rgs_launcher.py")
            return
        launcher.open_update_window(self, on_restart=self.restart_app)

    def restart_app(self):
        launcher = sys.modules.get("rgs_launcher")
        if launcher is not None:
            launcher.RESTART_REQUESTED = True
        self.on_close()

    def on_close(self):
        self._save_settings()
        try:
            self.disconnect()
        finally:
            self.after(200, self.destroy)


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
