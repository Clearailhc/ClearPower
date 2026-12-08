"""Battery readings from both power_supply unit families, and finding the battery.

The kernel lets a battery report energy (ENERGY_*, POWER_NOW: uWh, uW) or charge
(CHARGE_*, CURRENT_NOW: uAh, uA). Both describe the same battery; both must give the
same watts, watt-hours and runtime instead of zeros.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from clearpowerd.runtime import Runtime  # noqa: E402
from clearpowerd.sources.battery import Battery, find_battery  # noqa: E402

# One discharge at 12 V, 1 A, 3 of 5 Ah left, in both unit families.
COMMON = {"STATUS": "Discharging", "CAPACITY": "60", "VOLTAGE_NOW": "12000000"}
ENERGY = {"POWER_NOW": "12000000", "ENERGY_NOW": "36000000",
          "ENERGY_FULL": "60000000", "ENERGY_FULL_DESIGN": "60000000"}
CHARGE = {"CURRENT_NOW": "1000000", "CHARGE_NOW": "3000000",
          "CHARGE_FULL": "5000000", "CHARGE_FULL_DESIGN": "5000000"}


def make_supply(root, name, uevent=None, **files):
    d = os.path.join(root, name)
    os.makedirs(d)
    if uevent is not None:
        files["uevent"] = "".join(f"POWER_SUPPLY_{k}={v}\n" for k, v in uevent.items())
    for k, v in files.items():
        with open(os.path.join(d, k), "w") as f:
            f.write(v + "\n")
    return d


def read(uevent):
    with tempfile.TemporaryDirectory() as root:
        b = Battery.__new__(Battery)
        b.__init__()
        b.base = make_supply(root, "BAT0", uevent)
        b.present = True
        return b.read()


class BatteryUnits(unittest.TestCase):
    def test_charge_units_match_energy_units(self):
        e = read({**COMMON, **ENERGY})
        c = read({**COMMON, **CHARGE})
        for k in ("bat_w", "bat_energy_wh", "bat_full_wh", "bat_design_wh", "bat_pct"):
            self.assertAlmostEqual(e[k], c[k], places=6, msg=k)
        self.assertAlmostEqual(c["bat_w"], -12.0)
        self.assertAlmostEqual(c["bat_energy_wh"], 36.0)

    def test_charge_units_give_a_runtime(self):
        c = read({**COMMON, **CHARGE})
        rt = Runtime()
        rt.add(0.0, c["bat_energy_wh"], c["bat_status"])
        est = rt.estimate(c["bat_energy_wh"], 0.0, abs(c["bat_w"]))
        self.assertAlmostEqual(est["runtime_min_10"], 180.0)

    def test_charge_conversion_prefers_design_voltage(self):
        c = read({**COMMON, **CHARGE, "VOLTAGE_MIN_DESIGN": "11000000"})
        self.assertAlmostEqual(c["bat_full_wh"], 55.0)   # steady, not following VOLTAGE_NOW
        self.assertAlmostEqual(c["bat_w"], -12.0)        # power is instantaneous: V_now * I

    def test_negative_power_now_is_not_flipped(self):
        e = read({**COMMON, **ENERGY, "POWER_NOW": "-12000000"})
        self.assertAlmostEqual(e["bat_w"], -12.0)


class FindBattery(unittest.TestCase):
    def test_configured_battery_wins(self):
        with tempfile.TemporaryDirectory() as root:
            make_supply(root, "BAT0", type="Battery")
            make_supply(root, "BAT1", type="Battery")
            self.assertEqual(find_battery("BAT0", root), "BAT0")

    def test_falls_back_to_the_system_battery(self):
        with tempfile.TemporaryDirectory() as root:
            make_supply(root, "AC", type="Mains")
            make_supply(root, "hidpp_battery_0", type="Battery", scope="Device")
            make_supply(root, "BAT1", type="Battery")
            self.assertEqual(find_battery("BAT0", root), "BAT1")

    def test_no_battery_keeps_the_name(self):
        with tempfile.TemporaryDirectory() as root:
            make_supply(root, "AC", type="Mains")
            self.assertEqual(find_battery("BAT0", root), "BAT0")
        self.assertEqual(find_battery("BAT0", "/nonexistent"), "BAT0")


if __name__ == "__main__":
    unittest.main()
