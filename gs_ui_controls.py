"""The control boxes in the right panel (V2 rocket, LoRa bridge,
simulator), their 'Not connected' gating, and the actions behind their buttons."""

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from gs_links import BleV2Link, SimLink
from gs_config import APP_NAME
from gs_widgets import IconButton


class ControlsMixin:
    """Control boxes for V2, the LoRa bridge and the simulator, and their actions (part of App)."""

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
        b("Update files", self.v2_update, 9, 0, 3)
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

