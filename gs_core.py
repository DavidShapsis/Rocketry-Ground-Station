"""Core of the ground station: profiles, packet parsing, flight model, logging.

Nothing in here touches the GUI or a radio, so it can be tested on its own.

Every packet, whatever rocket it came from, is turned into a dict that uses
the canonical field names below. The GUI only knows these names, so a new
rocket only needs a profile (or JSON packets using these names).

    t_ms      rocket clock, ms
    state     flight state text (PAD, BOOST, ..., or ARMED/SAFE for V2)
    alt_m     altitude above ground, m
    vel_mps   vertical velocity, m/s (derived from altitude if missing)
    vbat_v    battery voltage, V
    soc_pct   battery state of charge, %
    event     event name, empty if none
    roll_deg, pitch_deg, yaw_deg
"""

import csv
import datetime
import json
import os
import sys
import time
from collections import deque

FT_PER_M = 3.28084

# Field aliases, keyed by lower-case name. Value is (canonical name, converter).
# Anything not listed is kept under its own name as an "extra" field.
_ALIASES = {
    "t_ms": ("t_ms", None), "time_ms": ("t_ms", None),
    "t_s": ("t_s", None), "time(s)": ("t_s", None), "time_s": ("t_s", None),
    "state": ("state", None), "event": ("event", None),
    "alt": ("alt_m", None), "altitude": ("alt_m", None), "alt_m": ("alt_m", None),
    "kf_alt_m": ("alt_m", None),
    "alt_ft": ("alt_m", lambda v: v / FT_PER_M),
    "altitude(ft)": ("alt_m", lambda v: v / FT_PER_M),
    "vel": ("vel_mps", None), "velocity": ("vel_mps", None), "vel_mps": ("vel_mps", None),
    "kf_vel_mps": ("vel_mps", None),
    "vel_fps": ("vel_mps", lambda v: v / FT_PER_M),
    "speed_bmp(ft/s)": ("vel_mps", lambda v: v / FT_PER_M),
    "vbat_mv": ("vbat_v", lambda v: v / 1000.0),
    "vbat": ("vbat_v", None), "vbat_v": ("vbat_v", None),
    "soc": ("soc_pct", None), "soc_pct": ("soc_pct", None),
    "roll": ("roll_deg", None), "roll_deg": ("roll_deg", None), "roll(deg)": ("roll_deg", None),
    "pitch": ("pitch_deg", None), "pitch_deg": ("pitch_deg", None), "pitch(deg)": ("pitch_deg", None),
    "yaw": ("yaw_deg", None), "yaw_deg": ("yaw_deg", None), "yaw(deg)": ("yaw_deg", None),
}

TEXT_FIELDS = {"state", "event", "servo", "flags"}

# Built-in profiles. Extra ones can be dropped into the profiles folder as JSON.
BUILTIN_PROFILES = [
    {
        "id": "v3_lora",
        "name": "Model Rocket V3 (LoRa via USB bridge)",
        "link": "serial_bridge",
        "format": "csv",
        "fields": ["t_ms", "state", "kf_alt_m", "kf_vel_mps", "vbat_mv", "soc_pct", "event"],
        "lora_from": 1,
        "baud": 115200,
        "notes": "RFM95W 915 MHz, Bw125Cr45Sf128, rocket addr 1 -> bridge addr 2. "
                 "Plug the LoRa bridge Pico into USB and pick its COM port.",
    },
    {
        "id": "v2_ble",
        "name": "Model Rocket V2 (Pico W Bluetooth)",
        "link": "ble_rocketv2",
        "ble_name": "rocketv2",
        "settings_fields": [{"key": "ble_name", "label": "Rocket hostname (Bluetooth name)",
                             "default": "rocketv2"}],
        "notes": "Talks straight to the rocket Pico W over this laptop's Bluetooth. "
                 "Pad range only. Unplug or turn off the Ground Pico W so it does "
                 "not hold the connection.",
    },
    {
        "id": "generic_bridge",
        "name": "Generic LoRa bridge (any address, JSON / key=value / CSV)",
        "link": "serial_bridge",
        "format": "auto",
        "lora_from": None,
        "baud": 115200,
        "notes": "For future rockets. Send JSON like {\"alt_m\":12.3,\"state\":\"BOOST\"} "
                 "and it shows up with no new profile.",
    },
    {
        "id": "generic_serial",
        "name": "Generic USB serial (rocket plugged in, JSON / key=value lines)",
        "link": "serial",
        "format": "auto",
        "baud": 115200,
        "notes": "Reads text lines straight from a board on USB. Lines that are not "
                 "JSON or key=value go to the Raw tab only.",
    },
    {
        "id": "udp",
        "name": "Wi-Fi UDP (future Pi Zero telemetry)",
        "link": "udp",
        "format": "auto",
        "udp_port": 5005,
        "settings_fields": [{"key": "udp_port", "label": "Listen port", "default": 5005, "type": "int"}],
        "notes": "Listens on UDP port 5005 on every network adapter. Each datagram "
                 "holds one or more JSON / key=value lines.",
    },
    {
        "id": "sim",
        "name": "Simulator (fake V3 flight, no hardware)",
        "link": "sim",
        "format": "csv",
        "fields": ["t_ms", "state", "kf_alt_m", "kf_vel_mps", "vbat_mv", "soc_pct", "event"],
        "notes": "Generates V3 format packets so you can test the screen. "
                 "Press Launch in the side panel.",
    },
]


def app_dir():
    """Folder next to the script, or next to the .exe when frozen."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def load_profiles(folder=None):
    """Built-in profiles plus any *.json in the profiles folder.
    A JSON profile with the same id as a built-in one replaces it."""
    profiles = {p["id"]: dict(p) for p in BUILTIN_PROFILES}
    errors = []
    if folder:
        folders = [folder]
    else:
        # profiles shipped with the code (repo), then local ones next to the .exe
        folders = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "profiles"),
                   os.path.join(app_dir(), "profiles")]
    seen = set()
    for folder in folders:
        key = os.path.normcase(os.path.abspath(folder))
        if key in seen or not os.path.isdir(folder):
            continue
        seen.add(key)
        for name in sorted(os.listdir(folder)):
            if not name.lower().endswith(".json"):
                continue
            path = os.path.join(folder, name)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    p = json.load(f)
                if not p.get("enabled", True):
                    continue
                if "id" not in p or "link" not in p:
                    raise ValueError("needs at least 'id' and 'link'")
                p.setdefault("name", p["id"])
                profiles[p["id"]] = p
            except Exception as e:  # a bad file must not stop the app
                errors.append("{}: {}".format(name, e))
    return list(profiles.values()), errors


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def to_value(s):
    if isinstance(s, (int, float)):
        return s
    s = str(s).strip()
    if s == "":
        return ""
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        return s


def normalize(raw):
    """Map a dict with any known field names onto canonical names."""
    out = {}
    for k, v in raw.items():
        key = str(k).strip()
        target, conv = _ALIASES.get(key.lower(), (key, None))
        if target in TEXT_FIELDS:
            out[target] = "" if v is None else str(v).strip()
            continue
        val = to_value(v) if not isinstance(v, (int, float)) else v
        if conv is not None and isinstance(val, (int, float)):
            val = conv(val)
        out[target] = val
    if "t_ms" not in out and isinstance(out.get("t_s"), (int, float)):
        out["t_ms"] = out["t_s"] * 1000.0
    return out


def _parse_kv(text):
    parts = [p for p in text.replace(";", ",").replace(" ", ",").split(",") if p]
    d = {}
    for p in parts:
        if "=" not in p:
            return None
        k, v = p.split("=", 1)
        d[k] = v
    return d or None


def parse_text(text, profile):
    """Turn one telemetry text packet into a canonical dict, or None.
    Returns (data, warning)."""
    text = text.strip()
    if not text:
        return None, None
    if text.startswith("{"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                return normalize(obj), None
        except ValueError:
            return None, "bad JSON"
    fmt = profile.get("format", "auto")
    fields = profile.get("fields")
    if fmt == "csv" and fields:
        parts = text.split(",")
        warning = None
        if len(parts) != len(fields):
            warning = "expected {} fields, got {}".format(len(fields), len(parts))
            if len(parts) < len(fields) - 1:
                return None, warning
        return normalize(dict(zip(fields, parts))), warning
    if "=" in text:
        d = _parse_kv(text)
        if d:
            return normalize(d), None
    return None, None


# ---------------------------------------------------------------------------
# Flight model: what the screen shows
# ---------------------------------------------------------------------------

STATE_ORDER = ["PAD", "BOOST", "COAST", "APOGEE", "DESCENT", "LANDED"]
LAUNCH_EVENTS = {"TAKEOFF_DETECTED", "LAUNCH", "LIFTOFF"}


class FlightModel:
    def __init__(self, maxlen=40000):
        self.maxlen = maxlen
        self.reset()

    def reset(self):
        self.t0 = time.monotonic()
        self.times = deque(maxlen=self.maxlen)
        self.alts = deque(maxlen=self.maxlen)
        self.vels = deque(maxlen=self.maxlen)
        self.event_marks = []        # (t, name)
        self.latest = {}
        self.max_alt = None
        self.state = None
        self.takeoff_t = None
        self.packets = 0
        self.bad_packets = 0
        self._recent = deque()
        self.last_rx_t = None
        self.rssi = None
        self.snr = None
        self._prev_alt = None
        self._prev_alt_t = None
        self._vel_est = None
        self.vel_derived = False

    def now(self):
        return time.monotonic() - self.t0

    def reset_max(self):
        self.max_alt = None

    def note_bad(self):
        self.bad_packets += 1

    def packet_rate(self):
        t = self.now()
        while self._recent and t - self._recent[0] > 5.0:
            self._recent.popleft()
        return len(self._recent) / 5.0

    def age(self):
        return None if self.last_rx_t is None else self.now() - self.last_rx_t

    def flight_time(self):
        return None if self.takeoff_t is None else self.now() - self.takeoff_t

    def ingest(self, data, meta=None):
        """Add one parsed packet. Returns a list of event strings for the log."""
        meta = meta or {}
        t = self.now()
        notes = []
        self.packets += 1
        self._recent.append(t)
        self.last_rx_t = t
        if meta.get("rssi") is not None:
            self.rssi = meta.get("rssi")
        if meta.get("snr") is not None:
            self.snr = meta.get("snr")

        alt = data.get("alt_m")
        vel = data.get("vel_mps")
        has_alt = isinstance(alt, (int, float))
        if has_alt and not isinstance(vel, (int, float)):
            # no velocity in the packet: estimate it from altitude
            if self._prev_alt is not None and t - self._prev_alt_t > 0.02:
                v = (alt - self._prev_alt) / (t - self._prev_alt_t)
                self._vel_est = v if self._vel_est is None else 0.5 * self._vel_est + 0.5 * v
            vel = self._vel_est
            self.vel_derived = vel is not None
        elif isinstance(vel, (int, float)):
            self.vel_derived = False
        if has_alt:
            self._prev_alt, self._prev_alt_t = alt, t
            self.times.append(t)
            self.alts.append(alt)
            self.vels.append(vel if isinstance(vel, (int, float)) else float("nan"))
            if self.max_alt is None or alt > self.max_alt:
                self.max_alt = alt

        merged = dict(self.latest)
        merged.update(data)
        if isinstance(vel, (int, float)):
            merged["vel_mps"] = vel
        self.latest = merged

        state = data.get("state")
        if state and state != self.state:
            if self.state is not None:
                notes.append("State {} -> {}".format(self.state, state))
            if self.state == "PAD" and state in ("BOOST", "COAST") and self.takeoff_t is None:
                self.takeoff_t = t
            self.state = state

        ev = data.get("event")
        if ev:
            self.event_marks.append((t, ev))
            extra = ""
            if has_alt:
                extra = " at {:.1f} m".format(alt)
            notes.append("EVENT {}{}".format(ev, extra))
            if ev in LAUNCH_EVENTS and self.takeoff_t is None:
                self.takeoff_t = t
            if ev in LAUNCH_EVENTS:
                self.max_alt = alt if has_alt else None
        return notes


# ---------------------------------------------------------------------------
# Session logging
# ---------------------------------------------------------------------------

LOG_COLUMNS = ["pc_time", "pc_s", "rssi_dbm", "snr_db", "t_ms", "state", "alt_m",
               "vel_mps", "vbat_v", "soc_pct", "event", "roll_deg", "pitch_deg",
               "extras_json", "raw"]


class SessionLogger:
    """Writes every packet to a CSV, flushed each line so a crash loses nothing."""

    def __init__(self, profile_id, folder=None):
        folder = folder or os.path.join(app_dir(), "logs")
        os.makedirs(folder, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
        base = os.path.join(folder, "{}_{}".format(stamp, profile_id))
        self.csv_path = base + ".csv"
        self.events_path = base + "_events.txt"
        self._f = open(self.csv_path, "w", newline="", encoding="utf-8")
        self._w = csv.writer(self._f)
        self._w.writerow(LOG_COLUMNS)
        self._f.flush()
        self._ef = open(self.events_path, "a", encoding="utf-8")

    def packet(self, pc_s, data, meta, raw):
        known = set(LOG_COLUMNS)
        extras = {k: v for k, v in data.items() if k not in known and k != "t_s"}
        row = [datetime.datetime.now().isoformat(timespec="milliseconds"),
               "{:.3f}".format(pc_s), meta.get("rssi", ""), meta.get("snr", "")]
        for k in LOG_COLUMNS[4:13]:
            v = data.get(k, "")
            row.append("{:.4f}".format(v) if isinstance(v, float) else v)
        row.append(json.dumps(extras) if extras else "")
        row.append(raw)
        self._w.writerow(row)
        self._f.flush()

    def event(self, text):
        self._ef.write("{} {}\n".format(datetime.datetime.now().isoformat(timespec="milliseconds"), text))
        self._ef.flush()

    def close(self):
        for f in (self._f, self._ef):
            try:
                f.close()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Reading a saved flight log for the viewer
# ---------------------------------------------------------------------------

def load_flight_log(path):
    """Read a V3 flight_NNN.csv, a V2 flight_log_N.txt, or a session log from
    this app. Returns dict(t=[s], alt=[m], vel=[m/s or nan], events=[(t, name)])."""
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
    if not rows:
        raise ValueError("file has no data rows")
    t, alt, vel, events = [], [], [], []
    t_first = None
    for r in rows:
        raw = {k: v for k, v in r.items() if k is not None}
        if "pc_s" in raw and raw.get("pc_s") not in (None, ""):
            ts = to_value(raw["pc_s"])
        else:
            d0 = normalize(raw)
            ts = d0.get("t_ms")
            ts = ts / 1000.0 if isinstance(ts, (int, float)) else None
        d = normalize({k: v for k, v in raw.items() if k not in ("pc_s", "pc_time", "raw", "extras_json")})
        a = d.get("alt_m")
        if not isinstance(ts, (int, float)) or not isinstance(a, (int, float)):
            continue
        if t_first is None:
            t_first = ts
        ts -= t_first
        t.append(ts)
        alt.append(a)
        v = d.get("vel_mps")
        vel.append(v if isinstance(v, (int, float)) else float("nan"))
        if d.get("event"):
            events.append((ts, d["event"]))
    if not t:
        raise ValueError("no rows with both a time and an altitude column")
    if all(v != v for v in vel):  # no velocity column: derive it
        vel = [float("nan")]
        for i in range(1, len(t)):
            dt = t[i] - t[i - 1]
            vel.append((alt[i] - alt[i - 1]) / dt if dt > 0 else float("nan"))
    return {"t": t, "alt": alt, "vel": vel, "events": events}
