"""Turns link messages into what you see: parses packets, updates the
readouts, graphs, event log, raw view and All fields table, and the flight log viewer."""

import os
import queue
import time
from tkinter import filedialog, messagebox, simpledialog

from gs_core import load_flight_log, parse_text
from gs_config import (APP_NAME, ARM_COLORS, DISARM_COLORS, STATE_COLORS, WINDOWS, FIELD_LABELS, FIELD_ORDER,
                       ALT_UNITS, VEL_UNITS)
from gs_sound import EVENT_SOUNDS


class TelemetryMixin:
    """Packet handling, readouts, graphs, logs and the flight log viewer (part of App)."""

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
        self._view_text = lambda: "{}: max {} {} @ {:.1f} s".format(
            name, self._fmt_len(peak), self.units, t_peak)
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
        """Altitude in the chosen unit (m, ft or mi)."""
        if m is None or not isinstance(m, (int, float)) or m != m:
            return "-"
        k, dec = ALT_UNITS[self.units]
        return "{:.{}f}".format(m * k, dec)

    def _fmt_vel(self, v):
        """Vertical velocity in the chosen unit (m/s, ft/s or mph)."""
        if v is None or not isinstance(v, (int, float)) or v != v:
            return "-"
        k, dec = VEL_UNITS[self.vel_units]
        return "{:.{}f}".format(v * k, dec)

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
        self.vel_lbl.configure(text="{} {}".format(self._fmt_vel(lt.get("vel_mps")), self.vel_units))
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
        k = ALT_UNITS[self.units][0]
        kv = VEL_UNITS[self.vel_units][0]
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
        vels = [v * kv for v in vels]
        # smallest y span: 1 unit, or 1 m when the unit is bigger than that (miles)
        self.alt_chart.draw(xs, alts, x0, x1, self.pal, self.pal["alt"], self.units, marks, self.fonts,
                            min_span=min(1.0, k))
        self.vel_chart.draw(xs, vels, x0, x1, self.pal, self.pal["vel"], self.vel_units, marks, self.fonts,
                            labels=False, min_span=min(1.0, kv))

