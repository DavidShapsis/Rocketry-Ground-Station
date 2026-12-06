"""Builds the main window and manages the panel layout: collapsible and
resizable panels, the CONTROLS / LOG sections, and the scrolling text boxes."""

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from gs_config import APP_NAME, WINDOWS, DEFAULT_LAYOUT
from gs_widgets import Chart, IconButton, Rail


class LayoutMixin:
    """Main window construction and panel layout (part of App, see gs_app.py)."""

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
        self.fullscreen_btn = custom(IconButton(top, "fullscreen", pal, self.toggle_fullscreen, size=28))
        self.fullscreen_btn.pack(side="right")
        self.bind("<F11>", lambda e: self.toggle_fullscreen())
        self.bind("<Escape>", lambda e: getattr(self, "_fullscreen", False) and self.toggle_fullscreen())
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
        self.main_menu.add_command(label="Update from repo", command=self.open_updater)
        self.main_menu.add_command(label="Settings", command=lambda: self.open_settings("Rocket"))
        self.main_menu.add_command(label="Paths and info", command=lambda: self.open_settings("Paths and info"))
        self.main_menu.add_separator()
        self.main_menu.add_command(label="Open flight log", command=self.open_flight_log)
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
        ttk.Button(bar, text="Open flight log", command=self.open_flight_log).pack(side="left", padx=6)
        self.live_view_btn = ttk.Button(bar, text="Back to live", command=self.close_file_view)
        self.view_lbl = ttk.Label(bar, text="", style="Muted.TLabel")
        self.view_lbl.pack(side="left", padx=4)
        self.vpane = self.style(tk.PanedWindow(center, orient="vertical", sashwidth=8, bd=0, sashrelief="flat",
                                               opaqueresize=True), bg="panel")
        self.vpane.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        self.alt_chart = self.style(Chart(self.vpane, "Altitude"), bg="panel")
        self.vel_chart = self.style(Chart(self.vpane, "Vertical velocity", "Velocity"), bg="panel")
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
            btn.bar_frame = fr
            return btn
        self.ctx_btn = bar(0, "CONTROLS", self.toggle_ctx, collapse_panel=True)
        self.ctx = ttk.Frame(right, style="Bg.TFrame")
        self.ctx.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        self._build_v2_panel()
        self._build_bridge_panel()
        self._build_sim_panel()
        self.log_btn = bar(2, "LOG", self.toggle_log)
        nb = self.log_nb = ttk.Notebook(right)
        self.log_clear_btn = ttk.Button(right, text="Clear", style="Small.TButton", command=self.clear_log)
        nb.grid(row=3, column=0, sticky="nsew", pady=(4, 0))
        ev, raw, fl = ttk.Frame(nb), ttk.Frame(nb), ttk.Frame(nb)
        nb.add(ev, text="Events")
        nb.add(raw, text="Raw")
        nb.add(fl, text="All fields")
        self.log_clear_bar_btn = ttk.Button(self.log_btn.bar_frame, text="Clear", style="Small.TButton",
                                            command=self.clear_log)
        nb.bind("<Configure>", lambda e: self._place_clear(), add="+")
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

    def toggle_fullscreen(self):
        """Whole screen, no title bar or taskbar. Same button (or F11 / Esc) to go back."""
        on = not getattr(self, "_fullscreen", False)
        self._fullscreen = on
        self.attributes("-fullscreen", on)
        self.fullscreen_btn.set_kind("exit_fullscreen" if on else "fullscreen")
        self._mark_dirty()

    def _fit_fields(self, e):
        w = max(140, e.width - 4)
        self.fields_tv.column("field", width=int(w * 0.52))
        self.fields_tv.column("value", width=w - int(w * 0.52))

    def _place_clear(self):
        """Clear sits beside the log tabs when there is room, otherwise in the LOG bar,
        so it never covers a tab (matters when Windows scales text up)."""
        if not self.layout.get("log", True):
            self.log_clear_btn.place_forget()
            self.log_clear_bar_btn.pack_forget()
            return
        fnt = tkfont.Font(font=self.fonts["norm"])
        tabs = sum(fnt.measure(self.log_nb.tab(i, "text")) + 26 for i in range(self.log_nb.index("end")))
        need = tabs + self.log_clear_btn.winfo_reqwidth() + 8
        if self.log_nb.winfo_width() >= need:
            self.log_clear_bar_btn.pack_forget()
            self.log_clear_btn.place(in_=self.log_nb, relx=1.0, x=-2, y=1, anchor="ne")
            self.log_clear_btn.lift()
        else:
            self.log_clear_btn.place_forget()
            self.log_clear_bar_btn.pack(side="right", padx=(0, 6), before=self.log_btn)

    def clear_log(self):
        """Clear the log tab you are looking at. Session log files are not touched."""
        tab = self.log_nb.index(self.log_nb.select())
        if tab == 2:
            self.fields_tv.delete(*self.fields_tv.get_children())
            return
        t = self.events_txt if tab == 0 else self.raw_txt
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.configure(state="disabled")
        self._follow[str(t)] = True
        if tab == 1:
            self._raw_lines = 0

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
        self._place_clear()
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
        self.layout["left_w"] = int(DEFAULT_LAYOUT["left_w"] * getattr(self, "ui_scale", 1.0))
        self.layout["right_w"] = int(DEFAULT_LAYOUT["right_w"] * getattr(self, "ui_scale", 1.0))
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

