"""Links: how packets get from a rocket to this program.

Every link runs in its own thread and talks to the GUI only through a queue
of tuples, so a slow radio can never freeze the screen:

    ("link", text, level)          connection status line
    ("log", text, level)           event log line
    ("packet", text, meta, raw)    telemetry text, parsed with the profile
    ("data", dict, meta, raw)      telemetry already in canonical fields
    ("raw", text)                  anything else, shown in the Raw tab
"""

import asyncio
import json
import math
import random
import socket
import threading
import time


class LinkBase:
    kind = "base"

    def __init__(self, q, profile):
        self.q = q
        self.profile = profile
        self._stop = threading.Event()
        self.thread = None

    def emit(self, *msg):
        self.q.put(msg)

    def start(self):
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def stop(self):
        self._stop.set()

    def run(self):
        raise NotImplementedError

    def send_line(self, text):
        self.emit("log", "This link cannot send", "warn")


# ---------------------------------------------------------------------------
# USB serial: LoRa bridge, or a board printing telemetry lines directly
# ---------------------------------------------------------------------------

def list_serial_ports():
    """[(device, label, is_pico)] for the port drop-down."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    out = []
    for p in sorted(list_ports.comports(), key=lambda p: p.device):
        is_pico = p.vid == 0x2E8A   # Raspberry Pi (RP2040 / RP2350 boards)
        label = "{} - {}".format(p.device, p.description or "serial port")
        if is_pico:
            label += " [Pico]"
        out.append((p.device, label, is_pico))
    return out


class SerialLink(LinkBase):
    kind = "serial"

    def __init__(self, q, profile, port, bridge):
        super().__init__(q, profile)
        self.port = port
        self.bridge = bridge
        self.ser = None
        self._wlock = threading.Lock()

    def run(self):
        import serial
        baud = int(self.profile.get("baud", 115200))
        warned = False
        while not self._stop.is_set():
            try:
                self.ser = serial.Serial(self.port, baud, timeout=0.2)
            except Exception as e:
                if not warned:
                    self.emit("link", "Cannot open {}: {}".format(self.port, e), "bad")
                    self.emit("log", "Cannot open {} ({}). Retrying every 2 s.".format(self.port, e), "warn")
                    warned = True
                self._stop.wait(2.0)
                continue
            warned = False
            self.emit("link", "Listening on {}".format(self.port), "good")
            self.emit("log", "Opened {}".format(self.port), "good")
            buf = b""
            try:
                while not self._stop.is_set():
                    chunk = self.ser.read(512)
                    if not chunk:
                        continue
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        self._handle(line.decode("utf-8", "replace").strip())
                    if len(buf) > 8192:      # no newline for a long time: drop it
                        buf = b""
            except Exception as e:
                if not self._stop.is_set():
                    self.emit("link", "{} lost: {}".format(self.port, e), "bad")
                    self.emit("log", "Serial port lost ({}). Replug the bridge; retrying.".format(e), "bad")
            finally:
                try:
                    self.ser.close()
                except Exception:
                    pass
                self.ser = None
            self._stop.wait(1.0)
        self.emit("link", "Disconnected", "idle")

    def _handle(self, line):
        if not line:
            return
        if self.bridge:
            if line.startswith("RX "):
                try:
                    obj = json.loads(line[3:])
                except ValueError:
                    self.emit("raw", "bad bridge line: " + line)
                    return
                want = self.profile.get("lora_from")
                if want is not None and obj.get("from") != want:
                    self.emit("raw", "ignored packet from LoRa address {}: {}".format(
                        obj.get("from"), obj.get("data", obj.get("hex", ""))))
                    return
                text = obj.get("data")
                if text is None and obj.get("hex"):
                    try:
                        text = bytes.fromhex(obj["hex"]).decode("utf-8", "replace")
                    except ValueError:
                        text = ""
                meta = {"rssi": obj.get("rssi"), "snr": obj.get("snr"),
                        "from": obj.get("from"), "id": obj.get("id")}
                self.emit("packet", text or "", meta, line)
            elif line.startswith("INFO "):
                self.emit("bridge", line[5:])
            elif line.startswith("ERR "):
                self.emit("log", "Bridge: " + line[4:], "bad")
            else:
                self.emit("raw", line)
        else:
            self.emit("packet", line, {}, line)

    def send_line(self, text):
        with self._wlock:
            if self.ser is None:
                self.emit("log", "Not connected", "warn")
                return
            try:
                self.ser.write((text.strip() + "\n").encode())
                self.emit("raw", ">> " + text.strip())
            except Exception as e:
                self.emit("log", "Send failed: {}".format(e), "bad")

    def stop(self):
        super().stop()


# ---------------------------------------------------------------------------
# UDP over Wi-Fi (for a future Pi Zero or ESP32 telemetry link)
# ---------------------------------------------------------------------------

class UdpLink(LinkBase):
    kind = "udp"

    def run(self):
        port = int(self.profile.get("udp_port", 5005))
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("0.0.0.0", port))
            sock.settimeout(0.3)
        except OSError as e:
            self.emit("link", "UDP port {} unavailable: {}".format(port, e), "bad")
            return
        self.emit("link", "Listening on UDP port {}".format(port), "good")
        self.emit("log", "Listening for UDP telemetry on port {} (allow it in Windows Firewall)".format(port))
        while not self._stop.is_set():
            try:
                data, addr = sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            for line in data.decode("utf-8", "replace").splitlines():
                if line.strip():
                    self.emit("packet", line.strip(), {"from": addr[0]}, line.strip())
        sock.close()
        self.emit("link", "Disconnected", "idle")


# ---------------------------------------------------------------------------
# Simulator: fake V3 flight using the V3 packet format
# ---------------------------------------------------------------------------

class SimLink(LinkBase):
    kind = "sim"

    def __init__(self, q, profile):
        super().__init__(q, profile)
        self.launch_req = threading.Event()

    def launch(self):
        self.launch_req.set()

    def run(self):
        self.emit("link", "Simulator running", "good")
        self.emit("log", "Simulator started. Press Launch to fly.", "info")
        dt = 0.05
        t_ms = random.randint(20000, 40000)
        state, alt, vel = "PAD", 0.0, 0.0
        vbat, n = 4050.0, 0
        burn_left, landed_since = 0.0, None
        apogee_locked = False
        pending_events = ["BOOT_COMPLETE"]
        while not self._stop.is_set():
            time.sleep(dt)
            t_ms += int(dt * 1000)
            n += 1
            vbat -= 0.004
            if state == "PAD" and self.launch_req.is_set():
                self.launch_req.clear()
                state, burn_left = "BOOST", 1.6
                pending_events.append("TAKEOFF_DETECTED")
            if state == "BOOST":
                acc = 70.0 - 9.81
                burn_left -= dt
                if burn_left <= 0:
                    state = "COAST"
                    pending_events.append("MOTOR_BURNOUT")
            elif state == "COAST":
                acc = -9.81 - 0.0015 * vel * abs(vel)
                if vel < 0 and not apogee_locked:
                    apogee_locked = True
                    state = "APOGEE"
                    pending_events.append("APOGEE_DETECTED")
            elif state == "APOGEE":
                acc = -9.81
                state = "DESCENT"
                pending_events.append("SERVO_DEPLOYED")
            elif state == "DESCENT":
                acc = None
                if alt > 0.0:
                    vel += (-6.0 - vel) * min(1.0, 2.0 * dt)   # parachute: settle at 6 m/s down
                    alt = max(0.0, alt + vel * dt)
                else:
                    vel = 0.0
                    if landed_since is None:
                        landed_since = t_ms
                    if t_ms - landed_since > 500:
                        state = "LANDED"
                        pending_events.append("LANDED")
            else:
                acc = None
            if acc is not None:
                vel += acc * dt
                alt = max(0.0, alt + vel * dt)
            noise_alt = alt + random.gauss(0, 0.15)
            event = pending_events.pop(0) if pending_events else ""
            if event or n % 10 == 0:     # same rule as V3: events now, else every 10th 20 Hz sample
                pkt = "{},{},{:.1f},{:.1f},{},{},{}".format(
                    t_ms, state, noise_alt, vel, int(vbat), max(0, min(100, int((vbat - 3300) / 9))), event)
                rssi = round(-60 - 25 * math.log10(1 + alt / 20.0) + random.gauss(0, 1.5), 1)
                self.emit("packet", pkt, {"rssi": rssi, "snr": round(9.5 + random.gauss(0, 0.7), 1),
                                           "from": 1}, "RX (sim) " + pkt)
        self.emit("link", "Disconnected", "idle")


# ---------------------------------------------------------------------------
# Bluetooth link for Model Rocket V2 (asyncio loop in a thread)
# ---------------------------------------------------------------------------

class BleV2Link(LinkBase):
    kind = "ble_rocketv2"

    def __init__(self, q, profile, ask, client_factory=None, scanner=None):
        super().__init__(q, profile)
        from gs_v2 import RocketV2Client
        self.loop = asyncio.new_event_loop()
        self.client = RocketV2Client(profile.get("ble_name", "rocketv2"), self.emit, ask,
                                     client_factory=client_factory, scanner=scanner)

    def run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def start(self):
        super().start()
        self.submit(self.client.connect())

    def submit(self, coro):
        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)

        def done(f):
            exc = f.exception()
            if exc is not None:
                self.emit("log", "Bluetooth task error: {}".format(exc), "bad")
        fut.add_done_callback(done)
        return fut

    def stop(self):
        fut = asyncio.run_coroutine_threadsafe(self.client.disconnect(), self.loop)
        try:
            fut.result(timeout=5)
        except Exception:
            pass
        self.loop.call_soon_threadsafe(self.loop.stop)
