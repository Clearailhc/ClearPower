"""Battery readings from /sys/class/power_supply/<BAT>.

One `uevent` read (~0.03 ms) carries every regular attribute. The charge-control
attributes go through the embedded controller and cost milliseconds each, so they
are refreshed only every `slow_every_s` seconds or when `invalidate()` is called
after the daemon itself writes them.
"""
import os
import time

from ..sysfs import read_int, read_str, read_bracketed


def find_battery(name, root="/sys/class/power_supply"):
    """`name` if it exists, else the first system battery (e.g. BAT1, CMB0), else `name`."""
    if os.path.isdir(os.path.join(root, name)):
        return name
    try:
        entries = sorted(os.listdir(root))
    except OSError:
        return name
    for e in entries:
        base = os.path.join(root, e)
        if read_str(os.path.join(base, "type")) == "Battery" and \
                read_str(os.path.join(base, "scope")) != "Device":   # skip mice, pens, ...
            return e
    return name


class Battery:
    def __init__(self, name="BAT0", slow_every_s=30):
        self.base = f"/sys/class/power_supply/{name}"
        self.present = os.path.isdir(self.base)
        self.slow_every = slow_every_s
        self._slow = {}
        self._slow_at = -1e9

    def _uevent(self):
        out = {}
        s = read_str(os.path.join(self.base, "uevent")) or ""
        for line in s.splitlines():
            k, _, v = line.partition("=")
            if k.startswith("POWER_SUPPLY_"):
                out[k[len("POWER_SUPPLY_"):]] = v
        return out

    @staticmethod
    def _i(d, key, default=0):
        try:
            return int(d.get(key, default))
        except ValueError:
            return default

    def invalidate(self):
        self._slow_at = -1e9

    def _slow_attrs(self):
        now = time.monotonic()
        if now - self._slow_at < self.slow_every:
            return self._slow
        behaviour, _ = read_bracketed(os.path.join(self.base, "charge_behaviour"))
        self._slow = {
            "charge_behaviour": behaviour or "auto",
            "charge_start_threshold": int(read_int(os.path.join(self.base, "charge_control_start_threshold")) or 0),
            "charge_end_threshold": int(read_int(os.path.join(self.base, "charge_control_end_threshold")) or 100),
        }
        self._slow_at = now
        return self._slow

    def read(self):
        if not self.present:
            return {"bat_present": False}
        u = self._uevent()
        status = u.get("STATUS", "Unknown")
        volt_uv = self._i(u, "VOLTAGE_NOW")
        # Some drivers sign power/current by direction; the status gives the direction below.
        power_uw = abs(self._i(u, "POWER_NOW"))
        if "POWER_NOW" not in u and "CURRENT_NOW" in u:
            power_uw = abs(self._i(u, "CURRENT_NOW")) * volt_uv / 1e6   # uA * uV -> uW
        if "ENERGY_FULL" in u or "CHARGE_FULL" not in u:
            energy_now = self._i(u, "ENERGY_NOW")
            energy_full = self._i(u, "ENERGY_FULL")
            energy_design = self._i(u, "ENERGY_FULL_DESIGN")
        else:
            # The battery reports charge (uAh) instead of energy (uWh): convert with one fixed
            # voltage so the runtime integrator sees a steady counter, not voltage sag.
            v = (self._i(u, "VOLTAGE_MIN_DESIGN") or volt_uv) / 1e6
            energy_now = self._i(u, "CHARGE_NOW") * v
            energy_full = self._i(u, "CHARGE_FULL") * v
            energy_design = self._i(u, "CHARGE_FULL_DESIGN") * v
        cap = self._i(u, "CAPACITY", -1)
        if cap < 0 and energy_full:
            cap = round(100 * energy_now / energy_full)
        # Sign convention: positive = into the battery (charging), negative = out.
        bat_w = power_uw / 1e6
        if status == "Discharging":
            bat_w = -bat_w
        elif status != "Charging":
            bat_w = 0.0
        out = {
            "bat_present": True,
            "bat_status": status,
            "bat_pct": int(max(cap, 0)),
            "bat_w": bat_w,
            "bat_energy_wh": energy_now / 1e6,
            "bat_full_wh": energy_full / 1e6,
            "bat_design_wh": energy_design / 1e6,
            "bat_v": volt_uv / 1e6,
            "cycle_count": self._i(u, "CYCLE_COUNT"),
            "bat_model": u.get("MODEL_NAME", ""),
            "bat_manufacturer": u.get("MANUFACTURER", ""),
        }
        out.update(self._slow_attrs())
        return out
