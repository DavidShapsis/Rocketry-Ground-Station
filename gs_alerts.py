"""Sounds and one-shot alerts: arm/disarm chirps, low battery, failing
sensor flags, link loss and the telemetry watchdog."""

from gs_config import TELEMETRY_TIMEOUT_S, LOW_BATT_V, LOW_SOC_PCT


class AlertsMixin:
    """Sounds, one-shot alerts and the telemetry watchdog (part of App)."""

    def sound(self, name):
        if self.sound_var.get():
            self.sounds.play(name)

    def _alert(self, key, text, sound, level="bad"):
        if key in self._alerts:
            return
        self._alerts.add(key)
        self.log_event(text, level)
        self.sound(sound)

    def _clear_alert(self, key, text=None):
        if key in self._alerts:
            self._alerts.discard(key)
            if text:
                self.log_event(text, "good")

    def _check_alerts(self, prev_state, data):
        new_state = self.model.state or ""
        if new_state.startswith("ARMED") and not prev_state.startswith("ARMED"):
            self.sound("armed")
        elif prev_state.startswith("ARMED") and new_state.startswith("SAFE"):
            self.sound("disarmed")
        vb, soc = data.get("vbat_v"), data.get("soc_pct")
        low = (isinstance(vb, (int, float)) and 0 < vb < LOW_BATT_V) or \
              (isinstance(soc, (int, float)) and 0 < soc < LOW_SOC_PCT and isinstance(vb, (int, float)) and vb > 0)
        if low:
            self._alert("battery", "Rocket battery LOW ({}{})".format(
                "{:.2f} V".format(vb) if isinstance(vb, (int, float)) else "",
                ", {}%".format(soc) if isinstance(soc, (int, float)) else ""), "alarm")
        flags = [data.get(k) for k in ("loop_ok", "baro_ok", "imu_ok")]
        if any(f == 0 for f in flags):
            names = [n for n, f in zip(("flight loop", "barometer", "IMU"), flags) if f == 0]
            self._alert("sensors", "Rocket check failing: " + ", ".join(names), "warn")
        elif all(f == 1 for f in flags):
            self._clear_alert("sensors", "Rocket sensors OK again")

    def _watchdog(self):
        """Telemetry stopped while a session is running."""
        if self.link is None or self.model.packets == 0:
            return
        if self.profile.get("link") == "ble_rocketv2" and not self._live_on:
            return                     # V2 only sends when asked
        if (self.model.state or "") == "LANDED":
            return                     # V3 stops sending after landing on purpose
        age = self.model.age()
        if age is not None and age > TELEMETRY_TIMEOUT_S:
            self._alert("telemetry", "NO TELEMETRY for {:.0f} s".format(age), "alarm")
        elif age is not None and age < 2:
            self._clear_alert("telemetry", "Telemetry back")

