"""Alert sounds: patterns and a player that never blocks the screen."""

import queue
import sys
import threading
import time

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
