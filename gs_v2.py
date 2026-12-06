"""Model Rocket V2 Bluetooth protocol, matching Rocket Pico/armlink.py and
Ground Pico/main.py.

Service  a3f1c0de-1111-4a5b-9c1d-5e6f7a8b9c01
CHR ...02  command / status: write a command, then read the reply
UPD ...03  over-the-air update channel

Commands on CHR: A arm, D disarm, F free, E eject, L lock, M1/M0 test mode,
T<ft> drop, O<s> timeout, S status, V live.
Status reply (7 fields): mode,drop_ft,timeout_s,servo,loop,baro,imu
  mode bit 0 = armed, bit 1 = test mode
Live reply (4 fields):   alt_ft,roll,pitch,<loop><baro><imu>
"""

import asyncio
import binascii
import hashlib
import os

SVC_UUID = "a3f1c0de-1111-4a5b-9c1d-5e6f7a8b9c01"
CHR_UUID = "a3f1c0de-1111-4a5b-9c1d-5e6f7a8b9c02"
UPD_UUID = "a3f1c0de-1111-4a5b-9c1d-5e6f7a8b9c03"

FT_PER_M = 3.28084
PROTECTED = ("main.py", "updater.py", "boot.py")
MAX_UPDATE_SIZE = 65536
CHUNK = 16
SERVO_NAMES = {"L": "LOCKED", "E": "EJECTED", "F": "FREE"}

UPD_ERRORS = {
    "E:armed": "rocket is armed, disarm it first",
    "E:auth": "wrong passcode (UPDATE_PASS differs between ground and rocket)",
    "E:name": "bad file name (must be .py, max 18 chars, not main.py or updater.py)",
    "E:size": "file size wrong or too big (64 KB max)",
    "E:seq": "packets were lost, try again",
    "E:hash": "checksum did not match, try again",
    "E:verify": "rocket flash write could not be verified",
    "E:fs": "rocket file system error",
    "E:order": "commands out of order, try again",
    "E:none": "nothing to roll back",
    "E:cmd": "unknown update command",
}


def explain(reply):
    if reply is None:
        return "no reply from rocket"
    return UPD_ERRORS.get(reply, reply)


def parse_reply(text):
    """Parse a CHR reply. Returns a dict with kind 'status' or 'live', or None."""
    p = text.strip().split(",")
    try:
        if len(p) == 7:
            a, d, o, sv, lp, bo, io = p
            mode = int(a)
            return {"kind": "status", "armed": bool(mode & 1), "test": bool(mode & 2),
                    "drop_ft": float(d), "timeout_s": float(o), "servo": sv,
                    "loop_ok": lp == "1", "baro_ok": bo == "1", "imu_ok": io == "1",
                    "raw": text}
        if len(p) == 4:
            alt, roll, pitch, fl = p
            return {"kind": "live", "alt_ft": float(alt), "roll": float(roll),
                    "pitch": float(pitch), "flags": fl,
                    "loop_ok": fl[:1] == "1", "baro_ok": fl[1:2] == "1", "imu_ok": fl[2:3] == "1",
                    "raw": text}
    except (ValueError, IndexError):
        return None
    return None


def to_canonical(rep):
    """Turn a parsed reply into ground-station fields."""
    if rep["kind"] == "live":
        return {"alt_m": rep["alt_ft"] / FT_PER_M, "roll_deg": rep["roll"],
                "pitch_deg": rep["pitch"], "loop_ok": int(rep["loop_ok"]),
                "baro_ok": int(rep["baro_ok"]), "imu_ok": int(rep["imu_ok"])}
    state = "ARMED" if rep["armed"] else "SAFE"
    if rep["test"]:
        state += " (TEST)"
    return {"state": state, "servo": SERVO_NAMES.get(rep["servo"], rep["servo"]),
            "drop_ft": rep["drop_ft"], "timeout_s": rep["timeout_s"],
            "loop_ok": int(rep["loop_ok"]), "baro_ok": int(rep["baro_ok"]),
            "imu_ok": int(rep["imu_ok"])}


def _ang_spread(vals):
    d = [((v - vals[0] + 180) % 360) - 180 for v in vals]
    return max(d) - min(d)


def evaluate_pad_check(rows):
    """Same limits as check() in Ground Pico/main.py. rows are 'live' replies."""
    alts = [r["alt_ft"] for r in rows]
    rolls = [r["roll"] for r in rows]
    pitches = [r["pitch"] for r in rows]
    mean_alt = sum(alts) / len(alts)
    alt_spread = max(alts) - min(alts)
    problems = []
    if any(r["flags"] != "111" for r in rows):
        problems.append("loop, barometer or IMU flag not OK")
    if abs(mean_alt) > 5:
        problems.append("altitude {:.1f} ft is not near 0".format(mean_alt))
    if alt_spread > 1.5:
        problems.append("altitude noisy ({:.1f} ft spread)".format(alt_spread))
    if _ang_spread(rolls) > 3 or max(pitches) - min(pitches) > 3:
        problems.append("rocket is moving or IMU unstable")
    summary = "Alt: {:.1f} ft (spread {:.1f}) | roll: {:.0f} | pitch: {:.0f}".format(
        mean_alt, alt_spread, rolls[-1], pitches[-1])
    return (not problems), problems, summary


def valid_update_name(name):
    """Same rule as updater.valid_name() on the rocket."""
    return (name.endswith(".py") and "/" not in name and "\\" not in name
            and 3 < len(name) <= 18 and name not in PROTECTED)


def hash8(data):
    return binascii.hexlify(hashlib.sha256(data).digest())[:8].decode()


class RocketV2Client:
    """Async BLE client. All methods run on the link's asyncio loop.

    emit(kind, *args) sends things to the GUI. ask(kind, title, text) shows a
    dialog on the GUI thread and returns the answer (blocking, so it is called
    through asyncio.to_thread).
    """

    def __init__(self, name, emit, ask, client_factory=None, scanner=None):
        self.name = name
        self.emit = emit
        self.ask = ask
        self.client = None
        self.lock = asyncio.Lock()
        self.read_delay = 0.3     # Ground Pico waits 300 ms between write and read
        self.live = False
        self._live_task = None
        self.update_pass = "changeme123"
        self._client_factory = client_factory
        self._scanner = scanner
        self.last_status = None

    def log(self, text, level="info"):
        self.emit("log", text, level)

    # ---------------- connection ----------------
    def connected(self):
        return self.client is not None and self.client.is_connected

    async def connect(self):
        if self.connected():
            return True
        if self._client_factory is None:
            from bleak import BleakClient, BleakScanner
            self._client_factory = BleakClient
            self._scanner = BleakScanner
        for attempt in range(1, 4):
            self.emit("link", "Scanning for '{}' (try {}/3)...".format(self.name, attempt), "busy")
            try:
                dev = await self._scanner.find_device_by_name(self.name, timeout=8.0)
            except Exception as e:
                self.emit("link", "Bluetooth error: {}".format(e), "bad")
                self.log("Bluetooth scan failed: {}. Is Bluetooth on?".format(e), "warn")
                await asyncio.sleep(1.0)
                continue
            if dev is None:
                self.log("Rocket '{}' not found".format(self.name), "warn")
                continue
            try:
                self.client = self._client_factory(dev, disconnected_callback=self._on_disconnect,
                                                   timeout=15.0)
                await self.client.connect()
                if self.client.services.get_characteristic(CHR_UUID) is None:
                    self.log("Connected, but the rocket command characteristic is missing", "bad")
                    await self.client.disconnect()
                    continue
                self.emit("link", "Connected to {}".format(self.name), "good")
                self.log("Connected to {} ({})".format(self.name, getattr(dev, "address", "?")), "good")
                return True
            except Exception as e:
                self.log("Connect failed: {}".format(e), "warn")
                await asyncio.sleep(1.0)
        self.emit("link", "Rocket not found", "bad")
        return False

    def _on_disconnect(self, _client):
        self.emit("link", "Disconnected (will reconnect on next command)", "bad")
        self.log("Bluetooth link lost", "warn")

    async def disconnect(self):
        await self.set_live(False)
        if self.client is not None:
            try:
                await self.client.disconnect()
            except Exception:
                pass
        self.client = None
        self.emit("link", "Disconnected", "idle")

    # ---------------- command channel ----------------
    async def _xfer(self, cmd):
        async with self.lock:
            await self.client.write_gatt_char(CHR_UUID, cmd.encode(), response=True)
            await asyncio.sleep(self.read_delay)
            data = await self.client.read_gatt_char(CHR_UUID)
        return bytes(data).decode(errors="replace")

    async def command(self, cmd, quiet=False):
        """Send one command and return the parsed reply (or None)."""
        if not await self.connect():
            return None
        try:
            text = await self._xfer(cmd)
        except Exception as e:
            self.log("Command {} failed: {}".format(cmd, e), "warn")
            return None
        rep = parse_reply(text)
        if rep is None:
            self.log("Bad reply to {}: {!r}".format(cmd, text), "warn")
            return None
        if rep["kind"] == "status":
            self.last_status = rep
        self.emit("v2reply", rep, cmd)
        self.emit("data", to_canonical(rep), {}, "{} -> {}".format(cmd, text))
        if not quiet and rep["kind"] == "status":
            self.log(self.describe_status(rep))
        return rep

    @staticmethod
    def describe_status(rep):
        s = "Armed: {} | drop: {} ft | timeout: {} s | servo: {}".format(
            "YES" if rep["armed"] else "no", rep["drop_ft"], rep["timeout_s"],
            SERVO_NAMES.get(rep["servo"], rep["servo"]))
        s += " | mode: {}".format("TEST (NOT FOR FLIGHT)" if rep["test"] else "flight")
        ok = lambda b: "OK" if b else "FAIL"
        s += " | loop {} baro {} imu {}".format(ok(rep["loop_ok"]), ok(rep["baro_ok"]), ok(rep["imu_ok"]))
        if not rep["loop_ok"]:
            s += " (flight loop NOT running, sensor flags unreliable)"
        return s

    async def _ask(self, kind, title, text):
        return await asyncio.to_thread(self.ask, kind, title, text)

    # ---------------- live polling ----------------
    async def set_live(self, on, period=0.0):
        self.live = on
        if on and (self._live_task is None or self._live_task.done()):
            self._live_task = asyncio.ensure_future(self._live_loop(period))
        if not on and self._live_task is not None:
            await asyncio.sleep(0)
        self.emit("live", on)

    async def _live_loop(self, period):
        fails = 0
        while self.live:
            rep = await self.command("V", quiet=True)
            if rep is None:
                fails += 1
                if fails >= 5:
                    self.log("Live view stopped after 5 failed reads", "warn")
                    self.live = False
                    self.emit("live", False)
                    return
                await asyncio.sleep(1.0)
            else:
                fails = 0
            await asyncio.sleep(period)

    # ---------------- higher level actions ----------------
    async def pad_check(self):
        was_live = self.live
        self.live = False
        rows = []
        try:
            for _ in range(6):
                rep = await self.command("V", quiet=True)
                if rep is None or rep["kind"] != "live":
                    self.log("PAD CHECK FAIL: no live data from rocket", "bad")
                    self.emit("sound", "fail")
                    return False
                rows.append(rep)
                await asyncio.sleep(0.3)
            ok, problems, summary = evaluate_pad_check(rows)
            self.log(summary)
            for p in problems:
                self.log("PAD CHECK FAIL: " + p, "bad")
            if ok:
                self.log("PAD CHECK PASSED", "good")
                self.emit("sound", "ok")
            else:
                self.emit("sound", "fail")
            return ok
        finally:
            if was_live:
                await self.set_live(True)

    async def arm(self):
        st = await self.command("S", quiet=True)
        if st is None or st["kind"] != "status":
            self.log("Not armed: no status from rocket", "bad")
            self.emit("sound", "fail")
            return
        if st["armed"]:
            self.log("Rocket is already ARMED", "warn")
            return
        if st["servo"] != "L":
            self.log("Not armed: servo is {}. The rocket only arms with the servo LOCKED. "
                     "Press Lock first.".format(SERVO_NAMES.get(st["servo"], st["servo"])), "bad")
            self.emit("sound", "fail")
            return
        if st["test"]:
            if not await self._ask("yesno", "Test mode",
                                   "WARNING: rocket is in TEST MODE (2 readings, 1.5 ft drop).\n"
                                   "Do not fly like this.\n\nArm in test mode?"):
                self.log("Not armed.")
                return
        self.log("Running pad check before arming...")
        if not await self.pad_check():
            ans = await self._ask("text", "Pad check FAILED",
                                  "WARNING: pad check FAILED. Arming now may cause a bad deployment.\n\n"
                                  "Type ARM to arm anyway:")
            if (ans or "").strip() != "ARM":
                self.log("Not armed.", "bad")
                return
        rep = await self.command("A", quiet=True)
        if rep is not None and rep["kind"] == "status" and rep["armed"]:
            self.log("ARMED. " + self.describe_status(rep), "bad")
        else:
            self.log("Arm command sent but rocket did not report armed", "bad")
            self.emit("sound", "fail")

    async def toggle_test(self):
        st = await self.command("S", quiet=True)
        if st is None:
            return
        if st["armed"]:
            self.log("Disarm before changing test mode (rocket ignores it while armed)", "warn")
            return
        rep = await self.command("M0" if st["test"] else "M1", quiet=True)
        if rep is not None:
            self.log("Test mode is now {}".format("ON (NOT FOR FLIGHT)" if rep["test"] else "OFF (flight)"),
                     "warn" if rep["test"] else "good")

    async def set_param(self, letter, value, lo, hi, label):
        if not lo <= value <= hi:
            self.log("{} must be between {} and {}".format(label, lo, hi), "warn")
            return
        st = await self.command("S", quiet=True)
        if st is not None and st["armed"]:
            self.log("Disarm first: the rocket ignores {} while armed".format(label), "warn")
            return
        await self.command("{}{}".format(letter, value))

    # ---------------- over-the-air updates ----------------
    async def _uwrite(self, payload):
        try:
            await self.client.write_gatt_char(UPD_UUID, payload, response=True)
            return True
        except Exception:
            return False

    async def _ucmd(self, payload):
        async with self.lock:
            if not await self._uwrite(payload):
                return None
            await asyncio.sleep(0.05)
            try:
                data = await self.client.read_gatt_char(UPD_UUID)
            except Exception:
                return None
        return bytes(data).decode(errors="replace")

    async def _update_ready(self):
        if not await self.connect():
            return False
        if self.client.services.get_characteristic(UPD_UUID) is None:
            self.log("Rocket has no update channel. Install the new rocket files over USB once.", "bad")
            return False
        r = await self._ucmd(("P" + self.update_pass).encode())
        if r != "OK":
            self.log("Update refused: " + explain(r), "bad")
            return False
        return True

    async def _upload(self, path):
        name = os.path.basename(path)
        if name in PROTECTED:
            self.log("{} is protected and can only be changed over USB.".format(name), "bad")
            return False
        if not valid_update_name(name):
            self.log("{}: bad file name (must be .py, 4 to 18 chars)".format(name), "bad")
            return False
        with open(path, "rb") as f:
            data = f.read()
        if not 0 < len(data) <= MAX_UPDATE_SIZE:
            self.log("{}: size {} bytes, must be 1 to {}".format(name, len(data), MAX_UPDATE_SIZE), "bad")
            return False
        if not await self._update_ready():
            return False
        for p in ("N" + name, "S{},{}".format(len(data), hash8(data))):
            r = await self._ucmd(p.encode())
            if r != "OK":
                self.log("Update refused: " + explain(r), "bad")
                return False
        n = (len(data) + CHUNK - 1) // CHUNK
        shown = -1
        async with self.lock:
            for seq in range(n):
                chunk = b"D" + bytes((seq >> 8, seq & 255)) + data[seq * CHUNK:(seq + 1) * CHUNK]
                if not await self._uwrite(chunk):
                    self.log("Transfer failed at {}%, nothing was installed".format(seq * 100 // n), "bad")
                    return False
                pct = (seq + 1) * 100 // n
                if pct // 10 != shown:
                    shown = pct // 10
                    self.emit("progress", "{} {}%".format(name, pct))
        r = await self._ucmd(b"C")
        if r != "OK":
            self.log("Install failed: " + explain(r), "bad")
            return False
        self.log("Installed {} ({} bytes)".format(name, len(data)), "good")
        return True

    async def update(self, paths):
        was_live = self.live
        self.live = False
        try:
            st = await self.command("S", quiet=True)
            if st is not None and st["armed"]:
                self.log("Update refused: rocket is armed, disarm it first", "bad")
                return
            for p in paths:
                if not await self._upload(p):
                    self.log("Update stopped. Files installed before this one stay pending until reboot.", "warn")
                    return
            if await self._ask("yesno", "Reboot rocket", "Reboot rocket now to run the new code?"):
                r = await self._ucmd(b"R")
                if r == "OK":
                    self.log("Rocket rebooting. Wait about 10 s, then Status and Pad check. "
                             "Settings are back to defaults.", "good")
                else:
                    self.log("Reboot refused: " + explain(r), "bad")
        finally:
            self.emit("progress", "")
            if was_live:
                await self.set_live(True)

    async def reboot(self):
        if not await self._ask("yesno", "Reboot", "Reboot the rocket Pico?"):
            return
        if not await self._update_ready():
            return
        r = await self._ucmd(b"R")
        if r == "OK":
            self.log("Rocket rebooting. Wait about 10 s, then Status. Settings and test mode reset to defaults.")
        else:
            self.log("Reboot refused: " + explain(r), "bad")

    async def rollback(self):
        if not await self._ask("yesno", "Rollback", "Restore the previous code on the rocket and reboot?"):
            return
        if not await self._update_ready():
            return
        r = await self._ucmd(b"K")
        if r == "OK":
            self.log("Rolled back. Rocket rebooting, wait about 10 s.", "good")
        else:
            self.log("Rollback failed: " + explain(r), "bad")
