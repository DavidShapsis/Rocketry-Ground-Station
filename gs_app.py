"""The main window. App is composed from focused mixins, one per concern:

    LayoutMixin      gs_ui_layout.py
    ControlsMixin    gs_ui_controls.py
    SettingsMixin    gs_ui_settings.py
    TelemetryMixin   gs_ui_telemetry.py
    AlertsMixin      gs_alerts.py

This file keeps the core: start-up, saved settings, theme, profiles and ports,
connecting / disconnecting links, and shutdown."""

import json
import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import gs_core
from gs_core import FlightModel, SessionLogger, load_profiles
from gs_links import BleV2Link, SerialLink, SimLink, UdpLink, list_serial_ports
from gs_config import (APP_NAME, VERSION, PALETTES, READOUT_SIZES, ARM_COLORS, DISARM_COLORS,
                       DEFAULT_LAYOUT, ASSETS, ALT_UNITS, VEL_UNITS, ui_font, mono_font)
from gs_sound import SoundPlayer
from gs_ui_layout import LayoutMixin
from gs_ui_controls import ControlsMixin
from gs_ui_settings import SettingsMixin
from gs_ui_telemetry import TelemetryMixin
from gs_alerts import AlertsMixin


class App(LayoutMixin, ControlsMixin, SettingsMixin, TelemetryMixin, AlertsMixin, tk.Tk):
    """Rocket Ground Station main window. Core start-up, settings, theme, profiles and links;
    everything else comes from the mixins listed at the top of this file."""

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
        if self.units not in ALT_UNITS:
            self.units = "m"
        self.vel_units = self.settings.get("vel_units", "ft/s" if self.units == "ft" else "m/s")
        if self.vel_units not in VEL_UNITS:
            self.vel_units = "m/s"
        self.theme = self.settings.get("theme", "night")
        self.pal = PALETTES[self.theme]
        self._styled = []
        self._chart_dirty = True
        self._raw_lines = 0
        self.v2_info = {}

        fam, mono = ui_font(), mono_font()
        self.fonts = {
            "small": (fam, 9), "norm": (fam, 10), "bold": (fam, 10, "bold"), "axis": (fam, 11, "bold"),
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
        self.vel_units_var = tk.StringVar(value=self.vel_units)
        self.layout = dict(DEFAULT_LAYOUT)
        try:   # 1.333 = 96 dpi; Windows 125% / 150% scaling raises it
            self.ui_scale = max(1.0, float(self.tk.call("tk", "scaling")) / 1.3333)
        except (tk.TclError, ValueError):
            self.ui_scale = 1.0
        self.layout["left_w"] = int(DEFAULT_LAYOUT["left_w"] * self.ui_scale)
        self.layout["right_w"] = int(DEFAULT_LAYOUT["right_w"] * self.ui_scale)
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
        self.vel_units_var.trace_add("write", self.set_units)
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
        s.update(units=self.units, vel_units=self.vel_units, theme=self.theme, geometry=self.geometry(), layout=self.layout,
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
        st.configure("Small.TButton", padding=(8, 1), font=self.fonts["small"])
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
        self.vel_units = self.vel_units_var.get()
        if self.file_view is not None and self._view_text:
            self.view_lbl.configure(text=self._view_text())
        self._update_readouts()
        self._mark_dirty()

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

    def toggle_connect(self):
        if self.link is None:
            self.connect()
        else:
            self.disconnect()

    def profile_field(self, fd, profile=None):
        """Saved value of a profile's connection field (hostname, port...), or its default."""
        prof = profile or self.profile
        saved = self.settings.get("profile_fields", {}).get(prof["id"], {}).get(fd["key"], "")
        return saved if str(saved).strip() != "" else fd.get("default", "")

    def effective_profile(self):
        """The selected profile with the values from Settings > Rocket applied."""
        prof = dict(self.profile)
        for fd in prof.get("settings_fields", []):
            val = self.profile_field(fd, prof)
            if fd.get("type") == "int":
                try:
                    val = int(str(val).strip())
                except ValueError:
                    val = fd.get("default")
            prof[fd["key"]] = val
        return prof

    def connect(self):
        prof = self.effective_profile()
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

    def ask_from_thread(self, kind, title, text):
        holder = {"ev": threading.Event(), "ans": None}
        self.q.put(("ask", kind, title, text, holder))
        holder["ev"].wait()
        return holder["ans"]

    def on_close(self):
        self._save_settings()
        try:
            self.disconnect()
        finally:
            self.after(200, self.destroy)

