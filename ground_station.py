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
VERSION = "1.1"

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

STATE_COLORS = {
    "PAD": "accent", "BOOST": "bad", "COAST": "warn", "APOGEE": "mark",
    "DESCENT": "accent", "LANDED": "good", "SAFE": "good", "ARMED": "bad",
}

SOUND_EVENTS = {"TAKEOFF_DETECTED": (1200, 300), "APOGEE_DETECTED": (1600, 400),
                "SERVO_DEPLOYED": (1400, 200), "LANDED": (900, 600)}

WINDOWS = [("Last 30 s", 30), ("Last 2 min", 120), ("Last 10 min", 600), ("All", None)]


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


class Chart(tk.Canvas):
    """Light strip chart drawn straight on a Tk canvas (cheap on old laptops)."""

    def __init__(self, master, title, **kw):
        super().__init__(master, highlightthickness=0, **kw)
        self.title = title

    def draw(self, xs, ys, x0, x1, pal, color, unit, marks=(), fonts=None):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 50 or h < 40:
            return
        f_small = fonts["small"]
        L, R, T, B = 58, 12, 22, 22
        pw, ph = w - L - R, h - T - B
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
        if x1 - x0 <= 0:
            x1 = x0 + 1
        sx = pw / (x1 - x0)
        sy = ph / (hi - lo)
        X = lambda x: L + (x - x0) * sx
        Y = lambda y: T + ph - (y - lo) * sy
        # grid
        st = nice_step(hi - lo, 4)
        v = math.ceil(lo / st) * st
        while v <= hi:
            yy = Y(v)
            self.create_line(L, yy, L + pw, yy, fill=pal["grid"], width=2 if abs(v) < 1e-9 else 1)
            self.create_text(L - 6, yy, text="{:g}".format(round(v, 6)), anchor="e", fill=pal["muted"], font=f_small)
            v += st
        stx = nice_step(x1 - x0, 6)
        v = math.ceil(x0 / stx) * stx
        while v <= x1:
            xx = X(v)
            self.create_line(xx, T, xx, T + ph, fill=pal["grid"])
            self.create_text(xx, T + ph + 4, text="{:g}s".format(round(v, 3)), anchor="n", fill=pal["muted"], font=f_small)
            v += stx
        self.create_rectangle(L, T, L + pw, T + ph, outline=pal["grid"])
        lane_end = []                      # stagger labels so close events do not overlap
        for t, name in marks:
            if x0 <= t <= x1:
                xx = X(t)
                self.create_line(xx, T, xx, T + ph, fill=pal["mark"], dash=(4, 3))
                label = name.replace("_DETECTED", "").replace("_", " ")
                lane = next((i for i, e in enumerate(lane_end) if e < xx), len(lane_end))
                if lane == len(lane_end):
                    lane_end.append(0)
                tid = self.create_text(xx + 3, T + 3 + 13 * (lane % 6), text=label, anchor="nw",
                                       fill=pal["mark"], font=f_small)
                bb = self.bbox(tid)
                lane_end[lane] = bb[2] + 4 if bb else xx + 60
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
            "state": (fam, 20, "bold"), "mono": (mono, 9),
        }
        if self.settings.get("geometry"):
            self.geometry(self.settings["geometry"])
        else:
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            self.geometry("{}x{}+0+0".format(min(1366, sw - 20), min(760, sh - 90)))
            if sys.platform == "win32":
                self.after(10, lambda: self.state("zoomed"))
        self.minsize(1000, 620)
        self._build()
        self.apply_theme()
        self._select_profile(self.settings.get("profile", "v3_lora"))
        self.refresh_ports()
        for e in prof_errors:
            self.log_event("Profile file skipped: " + e, "warn")
        self.log_event("{} {} ready. Pick a profile and press Connect.".format(APP_NAME, VERSION))
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(50, self._drain)
        self.after(250, self._tick)

    # ------------------------------------------------------------------ settings
    def _load_settings(self):
        try:
            with open(self.settings_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_settings(self):
        s = self.settings
        s.update(units=self.units, theme=self.theme, geometry=self.geometry(),
                 profile=self.profile["id"] if self.profile else None,
                 port=self.port_var.get().split(" - ")[0], sound=self.sound_var.get(),
                 update_pass=self.pass_var.get(), window=self.window_var.get())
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
        st.configure("TButton", background=p["panel2"], foreground=p["fg"], padding=(8, 4))
        st.map("TButton", background=[("active", p["grid"]), ("disabled", p["panel"])],
               foreground=[("disabled", p["muted"])])
        st.configure("Accent.TButton", background=p["accent"], foreground="#ffffff")
        st.map("Accent.TButton", background=[("active", p["accent"])])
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
        for t in (self.events_txt, self.raw_txt):
            t.tag_configure("good", foreground=p["good"])
            t.tag_configure("warn", foreground=p["warn"])
            t.tag_configure("bad", foreground=p["bad"])
            t.tag_configure("muted", foreground=p["muted"])
            t.tag_configure("info", foreground=p["fg"])
        self._chart_dirty = True
        self._update_readouts()

    def toggle_theme(self):
        self.theme = "day" if self.theme == "night" else "night"
        self.pal = PALETTES[self.theme]
        self.apply_theme()

    # ------------------------------------------------------------------ layout
    def _build(self):
        f = self.fonts
        top = ttk.Frame(self, padding=(8, 6))
        top.pack(side="top", fill="x")
        # right-hand items are packed first so they never get squeezed off screen
        ttk.Button(top, text="Update...", command=self.open_updater).pack(side="right", padx=(4, 0))
        ttk.Button(top, text="Day / Night", command=self.toggle_theme).pack(side="right")
        self.units_btn = ttk.Button(top, text="Units: " + self.units, command=self.toggle_units, width=9)
        self.units_btn.pack(side="right", padx=4)
        self.sound_var = tk.BooleanVar(value=self.settings.get("sound", True))
        ttk.Checkbutton(top, text="Sound", variable=self.sound_var).pack(side="right", padx=4)
        ttk.Label(top, text="Profile").pack(side="left")
        self.profile_var = tk.StringVar()
        self.profile_cb = ttk.Combobox(top, textvariable=self.profile_var, state="readonly", width=38,
                                       values=[p["name"] for p in self.profiles])
        self.profile_cb.pack(side="left", padx=(4, 10))
        self.profile_cb.bind("<<ComboboxSelected>>", lambda e: self._select_profile_name(self.profile_var.get()))
        self.port_lbl = ttk.Label(top, text="Port")
        self.port_lbl.pack(side="left")
        self.port_var = tk.StringVar()
        self.port_cb = ttk.Combobox(top, textvariable=self.port_var, width=24)
        self.port_cb.pack(side="left", padx=(4, 2))
        self.port_btn = ttk.Button(top, text="Refresh", command=self.refresh_ports, width=8)
        self.port_btn.pack(side="left", padx=(0, 10))
        self.connect_btn = ttk.Button(top, text="Connect", style="Accent.TButton", command=self.toggle_connect,
                                      width=12)
        self.connect_btn.pack(side="left")

        body = ttk.Frame(self, style="Bg.TFrame")
        body.pack(side="top", fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        # ---- left: readouts + context controls
        left = ttk.Frame(body, padding=10, width=320)
        left.grid(row=0, column=0, sticky="nsw", padx=(8, 4), pady=8)
        left.grid_propagate(False)
        left.columnconfigure(0, weight=1)
        self.state_lbl = self.style(tk.Label(left, text="NO DATA", font=f["state"], pady=6),
                                    bg="panel2", fg="muted")
        self.state_lbl.grid(row=0, column=0, sticky="ew")
        r = 1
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
        self.notes_lbl = ttk.Label(left, text="", style="Muted.TLabel", wraplength=295, justify="left")
        self.notes_lbl.grid(row=r, column=0, sticky="new", pady=(10, 0)); r += 1


        # ---- center: charts
        center = ttk.Frame(body, padding=(6, 6))
        center.grid(row=0, column=1, sticky="nsew", padx=4, pady=8)
        center.columnconfigure(0, weight=1)
        center.rowconfigure(1, weight=1)
        center.rowconfigure(2, weight=1)
        bar = ttk.Frame(center)
        bar.grid(row=0, column=0, sticky="ew")
        self.window_var = tk.StringVar(value=self.settings.get("window", "Last 2 min"))
        ttk.Combobox(bar, textvariable=self.window_var, state="readonly", width=12,
                     values=[w[0] for w in WINDOWS]).pack(side="left")
        ttk.Button(bar, text="Open flight log...", command=self.open_flight_log).pack(side="left", padx=6)
        self.live_view_btn = ttk.Button(bar, text="Back to live", command=self.close_file_view)
        self.view_lbl = ttk.Label(bar, text="", style="Muted.TLabel")
        self.view_lbl.pack(side="left", padx=4)
        self.alt_chart = self.style(Chart(center, "Altitude"), bg="panel")
        self.alt_chart.grid(row=1, column=0, sticky="nsew", pady=(6, 3))
        self.vel_chart = self.style(Chart(center, "Vertical velocity"), bg="panel")
        self.vel_chart.grid(row=2, column=0, sticky="nsew", pady=(3, 0))
        for c in (self.alt_chart, self.vel_chart):
            c.bind("<Configure>", lambda e: self._mark_dirty())

        # ---- right: context controls on top, events / raw / fields below
        rcol = ttk.Frame(body, style="Bg.TFrame", width=340)
        rcol.grid(row=0, column=2, sticky="nse", padx=(4, 8), pady=8)
        rcol.grid_propagate(False)
        rcol.columnconfigure(0, weight=1)
        rcol.rowconfigure(1, weight=1)
        self.ctx = ttk.Frame(rcol, style="Bg.TFrame")
        self.ctx.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self._build_v2_panel()
        self._build_bridge_panel()
        self._build_sim_panel()
        right = ttk.Notebook(rcol)
        right.grid(row=1, column=0, sticky="nsew")
        ev = ttk.Frame(right)
        raw = ttk.Frame(right)
        fl = ttk.Frame(right)
        right.add(ev, text="Events")
        right.add(raw, text="Raw")
        right.add(fl, text="All fields")
        self.events_txt = self._text(ev)
        self.raw_txt = self._text(raw)
        self.fields_tv = ttk.Treeview(fl, columns=("v",), show="tree headings", height=20)
        self.fields_tv.heading("#0", text="Field")
        self.fields_tv.heading("v", text="Value")
        self.fields_tv.column("#0", width=140)
        self.fields_tv.column("v", width=170)
        self.fields_tv.pack(fill="both", expand=True)

        status = ttk.Frame(self, padding=(8, 2))
        status.pack(side="bottom", fill="x", before=body)
        self.link_dot = self.style(tk.Label(status, text="\u25cf", font=f["bold"]), bg="panel", fg="muted")
        self.link_dot.pack(side="left", padx=(0, 4))
        self.link_lbl = ttk.Label(status, text="Not connected", font=f["bold"])
        self.link_lbl.pack(side="left", padx=(0, 20))
        self.status_lbl = ttk.Label(status, text="Not logging", style="Muted.TLabel")
        self.status_lbl.pack(side="left")
        launcher = sys.modules.get("rgs_launcher")
        self.code_lbl = ttk.Label(status, text=launcher.describe_current() if launcher else "Code: source files",
                                  style="Muted.TLabel")
        self.code_lbl.pack(side="right")
        self.progress_lbl = ttk.Label(status, text="", style="Muted.TLabel")
        self.progress_lbl.pack(side="right", padx=(0, 20))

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
        t = self.style(tk.Text(fr, wrap="word", font=self.fonts["mono"], height=10, width=44, relief="flat",
                               padx=6, pady=4, state="disabled"),
                       bg="entry", fg="fg", insertbackground="fg")
        sb = ttk.Scrollbar(fr, command=t.yview)
        t.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        t.pack(side="left", fill="both", expand=True)
        return t

    def _build_v2_panel(self):
        p = self.v2_panel = ttk.LabelFrame(self.ctx, text="V2 rocket controls", padding=6)
        for c in range(6):
            p.columnconfigure(c, weight=1)

        def b(text, cmd, r, c, span=2, style="TButton"):
            w = ttk.Button(p, text=text, command=cmd, style=style)
            w.grid(row=r, column=c, columnspan=span, sticky="ew", padx=2, pady=2)
            return w
        b("Status", lambda: self.v2("command", "S"), 0, 0)
        self.live_btn = b("Live: off", self.v2_toggle_live, 0, 2)
        b("Pad check", lambda: self.v2("pad_check"), 0, 4)
        b("ARM", lambda: self.v2("arm"), 1, 0, 4, "Danger.TButton")
        b("Disarm", lambda: self.v2("command", "D"), 1, 4, 2, "Accent.TButton")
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
        ttk.Label(p, text="Update passcode").grid(row=7, column=0, columnspan=3, sticky="w", padx=2)
        self.pass_var = tk.StringVar(value=self.settings.get("update_pass", "changeme123"))
        ttk.Entry(p, textvariable=self.pass_var, show="*", width=10).grid(row=7, column=3, columnspan=3,
                                                                          sticky="ew", padx=2)
        b("Update files...", self.v2_update, 8, 0, 3)
        b("Rollback", lambda: self.v2("rollback"), 8, 3, 3)

    def _build_bridge_panel(self):
        p = self.bridge_panel = ttk.LabelFrame(self.ctx, text="LoRa bridge", padding=6)
        p.columnconfigure(1, weight=1)
        self.bridge_lbl = ttk.Label(p, text="Bridge: no heartbeat yet", style="Muted.TLabel", wraplength=280)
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
        ttk.Label(p, text="V3 firmware does not listen for uplink yet; this is for later rockets.",
                  style="Muted.TLabel", wraplength=300).grid(row=3, column=0, columnspan=3, sticky="w")

    def _build_sim_panel(self):
        p = self.sim_panel = ttk.LabelFrame(self.ctx, text="Simulator", padding=6)
        ttk.Button(p, text="Launch", style="Danger.TButton", command=self.sim_launch).pack(side="left", fill="x",
                                                                                          expand=True, padx=2)
        ttk.Button(p, text="Restart", command=self.sim_restart).pack(side="left", fill="x", expand=True, padx=2)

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
        self.profile_var.set(prof["name"])
        for w in (self.v2_panel, self.bridge_panel, self.sim_panel):
            w.pack_forget()
        link = prof["link"]
        if link == "ble_rocketv2":
            self.v2_panel.pack(fill="x")
        elif link == "serial_bridge":
            self.bridge_panel.pack(fill="x")
        elif link == "sim":
            self.sim_panel.pack(fill="x")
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
        self.file_view = None
        self._hide_file_view_ui()
        try:
            self.logger = SessionLogger(prof["id"])
            self.status_lbl.configure(text="Logging to " + self.logger.csv_path)
        except OSError as e:
            self.logger = None
            self.status_lbl.configure(text="NOT LOGGING: {}".format(e))
            self.log_event("Cannot create log file: {}".format(e), "bad")
        self.log_event("Connecting: " + prof["name"])
        self.link.start()
        self.connect_btn.configure(text="Disconnect", style="TButton")
        self.profile_cb.configure(state="disabled")
        self._mark_dirty()

    def disconnect(self):
        link, self.link = self.link, None
        if link is not None:
            threading.Thread(target=link.stop, daemon=True).start()
        if self.logger is not None:
            self.log_event("Session saved: " + self.logger.csv_path)
            self.logger.close()
            self.logger = None
        self.connect_btn.configure(text="Connect", style="Accent.TButton")
        self.profile_cb.configure(state="readonly")
        self._set_link("Not connected", "idle")
        self.live_btn.configure(text="Live: off")

    def _set_link(self, text, level):
        color = {"good": "good", "bad": "bad", "busy": "warn", "idle": "muted"}.get(level, "muted")
        self.link_dot.configure(fg=self.pal[color])
        self._styled = [(w, r) for w, r in self._styled if w is not self.link_dot]
        self.style(self.link_dot, bg="panel", fg=color)
        self.link_lbl.configure(text=text)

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

    def toggle_units(self):
        self.units = "ft" if self.units == "m" else "m"
        self.units_btn.configure(text="Units: " + self.units)
        self._update_readouts()
        self._mark_dirty()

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
        k = FT_PER_M if self.units == "ft" else 1.0
        self.view_lbl.configure(text="{}: max {:.1f} {} @ {:.1f} s".format(
            os.path.basename(path), peak * k, self.units, t_peak))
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
            self.live_btn.configure(text="Live: on" if msg[1] else "Live: off")
        elif kind == "progress":
            self.progress_lbl.configure(text=msg[1])

    def _ingest(self, data, meta, raw):
        notes = self.model.ingest(data, meta)
        if self.logger is not None:
            try:
                self.logger.packet(self.model.now(), data, meta, raw)
            except Exception as e:
                self.log_event("Log write failed: {}".format(e), "bad")
        for n in notes:
            level = "warn" if n.startswith("EVENT") else "info"
            self.log_event(n, level)
            if n.startswith("EVENT "):
                self._beep(n.split()[1])
        self._update_fields()
        self._update_readouts()
        self._mark_dirty()

    # ------------------------------------------------------------------ output widgets
    def log_event(self, text, level="info"):
        stamp = time.strftime("%H:%M:%S")
        t = self.events_txt
        t.configure(state="normal")
        t.insert("end", stamp + "  ", "muted")
        t.insert("end", text + "\n", level)
        if int(t.index("end-1c").split(".")[0]) > 2000:
            t.delete("1.0", "200.0")
        t.see("end")
        t.configure(state="disabled")
        if self.logger is not None and level != "muted":
            self.logger.event(text)

    def add_raw(self, text, level="info"):
        t = self.raw_txt
        t.configure(state="normal")
        t.insert("end", text + "\n", level)
        self._raw_lines += 1
        if self._raw_lines > 600:
            t.delete("1.0", "101.0")
            self._raw_lines -= 100
        t.see("end")
        t.configure(state="disabled")

    def _update_fields(self):
        tv = self.fields_tv
        latest = self.model.latest
        existing = set(tv.get_children())
        for k in sorted(latest):
            v = latest[k]
            s = "{:.3f}".format(v) if isinstance(v, float) else str(v)
            if k in existing:
                tv.item(k, values=(s,))
            else:
                tv.insert("", "end", iid=k, text=k, values=(s,))
        if self.model.rssi is not None:
            for k, v in (("rssi_dbm", self.model.rssi), ("snr_db", self.model.snr)):
                if k in existing:
                    tv.item(k, values=(v,))
                else:
                    tv.insert("", "end", iid=k, text=k, values=(v,))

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
            key = STATE_COLORS.get(st.split()[0], "accent")
            self.state_lbl.configure(text=st, bg=p[key], fg="#ffffff")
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
        self.vel_chart.draw(xs, vels, x0, x1, self.pal, self.pal["vel"], self.units + "/s", marks, self.fonts)

    def _beep(self, event):
        if not self.sound_var.get() or event not in SOUND_EVENTS or sys.platform != "win32":
            return
        freq, dur = SOUND_EVENTS[event]

        def go():
            try:
                import winsound
                winsound.Beep(freq, dur)
            except Exception:
                pass
        threading.Thread(target=go, daemon=True).start()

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
    app = App()
    launcher = sys.modules.get("rgs_launcher")
    if launcher is not None:
        launcher.CURRENT["mainloop_started"] = True
    app.mainloop()


if __name__ == "__main__":
    main()
