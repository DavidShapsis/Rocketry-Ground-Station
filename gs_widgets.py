"""Custom widgets drawn on Tk canvases (no images or emoji fonts needed):
the strip chart, toggle switch, icon buttons and collapsed-panel rails."""

import math
import tkinter as tk
import tkinter.font as tkfont

from gs_config import MARK_LABELS, nice_step, ui_font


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
        elif self.kind in ("fullscreen", "exit_fullscreen"):
            a, b, L = s * 0.22, s * 0.78, s * 0.2           # box edges and bracket arm length
            w = max(2, s * 0.08)
            out = self.kind == "fullscreen"
            for cx, cy, dx, dy in ((a, a, 1, 1), (b, a, -1, 1), (a, b, 1, -1), (b, b, -1, -1)):
                if out:      # brackets in the corners, arms pointing inward
                    pts = (cx, cy + dy * L, cx, cy, cx + dx * L, cy)
                else:        # corners point at the centre, arms run back out to the edges
                    px, py = m - dx * s * 0.11, m - dy * s * 0.11
                    pts = (px - dx * s * 0.16, py, px, py, px, py - dy * s * 0.16)
                self.create_line(*pts, fill=c, width=w, capstyle="round", joinstyle="round")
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
        m = 13
        if self.side == "left":      # panel on the left: arrow points right to open it
            self.create_polygon(m - 3, 14, m + 4, 20, m - 3, 26, fill=c, outline=c)
        else:
            self.create_polygon(m + 3, 14, m - 4, 20, m + 3, 26, fill=c, outline=c)
        self.create_text(m, 40, text=self.label, angle=90 if self.side == "left" else 270,
                         anchor="e" if self.side == "left" else "w", fill=c,
                         font=(ui_font(), 9, "bold"))
