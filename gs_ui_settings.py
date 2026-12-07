"""The top-left menu, the paged Settings window (Rocket, Display, Layout,
Updates, Paths and info), folders, and the hand-off to the repo updater."""

import os
import subprocess
import sys
import tkinter as tk
from tkinter import messagebox, ttk

import gs_core
from gs_config import APP_NAME, VERSION, READOUT_SIZES, ARM_COLORS, DISARM_COLORS, WINDOWS
from gs_widgets import ToggleSwitch


class SettingsMixin:
    """Top-left menu, paged Settings window, folders and the repo updater (part of App)."""

    SETTINGS_PAGES = ("Rocket", "Display", "Layout", "Updates", "Paths and info")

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
        self.set_fields = ttk.Frame(fr)                  # hostname etc., only for profiles that need it
        self.set_fields.grid(row=2, column=0, columnspan=3, sticky="ew")
        self.set_fields.columnconfigure(1, weight=1)
        self.set_notes = ttk.Label(fr, text="", style="Muted.TLabel", justify="left", wraplength=420)
        self.set_notes.grid(row=3, column=0, columnspan=3, sticky="w", pady=(8, 0))
        self._refresh_settings_profile()

        # Display
        fr = page_frame("Display")
        for row, label, var, opts in (
                (1, "Altitude units", self.units_var, (("Meters", "m"), ("Feet", "ft"), ("Miles", "mi"))),
                (2, "Velocity units", self.vel_units_var, (("m/s", "m/s"), ("ft/s", "ft/s"), ("mph", "mph")))):
            ttk.Label(fr, text=label).grid(row=row, column=0, sticky="w", pady=4)
            ub = ttk.Frame(fr)
            ub.grid(row=row, column=2, sticky="e")
            for i, (text, value) in enumerate(opts):
                ttk.Radiobutton(ub, text=text, value=value, variable=var).pack(
                    side="left", padx=(0, 8 if i < len(opts) - 1 else 0))
        ttk.Label(fr, text="Theme").grid(row=3, column=0, sticky="w", pady=4)
        th = ttk.Frame(fr)
        th.grid(row=3, column=2, sticky="e", pady=4)
        lt = ttk.Label(th, text="Light", cursor="hand2")
        lt.pack(side="left", padx=(0, 6))
        lt.bind("<Button-1>", lambda e: self.dark_var.set(False))
        sw = ToggleSwitch(th, self.dark_var, pal)
        self._custom.append(sw)
        sw.pack(side="left")
        dk = ttk.Label(th, text="Dark", cursor="hand2")
        dk.pack(side="left", padx=(6, 0))
        dk.bind("<Button-1>", lambda e: self.dark_var.set(True))
        combo_row(fr, 4, "Altitude / velocity text size", self.readout_var, list(READOUT_SIZES))
        combo_row(fr, 5, "ARM button color (V2)", self.arm_color_var, list(ARM_COLORS))
        combo_row(fr, 6, "Disarm button color (V2)", self.disarm_color_var, list(DISARM_COLORS))
        combo_row(fr, 7, "Graph time window", self.window_var, [w[0] for w in WINDOWS])
        toggle_row(fr, 8, "Sound (arming, pad check, alarms)", self.sound_var)
        ttk.Button(fr, text="Test sounds", command=self.test_sounds).grid(row=9, column=2, sticky="e", pady=4)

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
        ttk.Button(fr, text="Update from repo", style="Accent.TButton",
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
        self._build_profile_fields()

    def _build_profile_fields(self):
        """Rebuild the connection fields (e.g. hostname) for the selected profile."""
        for w in self.set_fields.winfo_children():
            w.destroy()
        state = "disabled" if self.link is not None else "normal"
        for i, fd in enumerate(self.profile.get("settings_fields", []) if self.profile else []):
            ttk.Label(self.set_fields, text=fd["label"]).grid(row=i, column=0, sticky="w", pady=4)
            var = tk.StringVar(value=str(self.profile_field(fd)))
            ent = ttk.Entry(self.set_fields, textvariable=var, state=state)
            ent.grid(row=i, column=1, sticky="ew", pady=4, padx=(10, 0))
            var.trace_add("write", lambda *a, fd=fd, var=var, pid=self.profile["id"]:
                          self.settings.setdefault("profile_fields", {}).setdefault(pid, {}).__setitem__(
                              fd["key"], var.get().strip()))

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

