import copy
import unittest

import fases
import rutas


class TestFases(unittest.TestCase):
    def setUp(self):
        self.catalog = rutas.read_json("catalogo_abb.json")

    def test_device_phase_and_pole_sequence(self):
        d4 = {"tag": "QF1", "poles": 4, "model": "XT1C 160 4P"}
        d3 = {"tag": "QF2", "poles": 3, "model": "S203M-C32"}
        d2 = {"tag": "QF3", "poles": 2, "model": "S201M-C16NA", "phase": "T"}
        self.assertEqual(fases.device_phase(d4, self.catalog), "RSTN")
        self.assertEqual(fases.pole_sequence(d4, self.catalog), ["R", "S", "T", "N"])
        self.assertEqual(fases.device_phase(d3, self.catalog), "RST")
        self.assertEqual(fases.pole_sequence(d3, self.catalog), ["R", "S", "T"])
        self.assertEqual(fases.device_phase(d2, self.catalog), "T")
        self.assertEqual(fases.pole_sequence(d2, self.catalog), ["T", "N"])

    def test_balance_phases_reduces_imbalance(self):
        proj = {
            "enclosure": {"id": "sr2-srn6420k"},
            "devices": [
                {"tag": "QF1", "circuit": "C1", "poles": 2, "model": "S201M-C32NA", "phase": "R"},
                {"tag": "QF2", "circuit": "C2", "poles": 2, "model": "S201M-C25NA", "phase": "R"},
                {"tag": "QF3", "circuit": "C3", "poles": 2, "model": "S201M-C20NA", "phase": "R"},
                {"tag": "QF4", "circuit": "C4", "poles": 2, "model": "S201M-C16NA", "phase": "R"},
                {"tag": "QF5", "circuit": "C5", "poles": 2, "model": "S201M-C16NA", "phase": "R"},
                {"tag": "QF6", "circuit": "C6", "poles": 2, "model": "S201M-C10NA", "phase": "R"},
            ],
        }
        before = fases.analyze_phases(proj, self.catalog)
        self.assertEqual(before["status"], "warning")
        self.assertEqual(before["imbalancePct"], 100.0)

        balanced, after = fases.balance_phases(proj, self.catalog)
        self.assertLess(after["imbalancePct"], 20.0)
        self.assertEqual(after["status"], "ok")
        assigned = {d["phase"] for d in balanced["devices"]}
        self.assertEqual(assigned, {"R", "S", "T"})

    def test_ts4_phase_analysis(self):
        ts4 = rutas.read_json("ts4_topografia.json")
        res = fases.analyze_phases(ts4, self.catalog)
        self.assertIn("loadsA", res)
        self.assertIn("byTag", res)
        self.assertGreater(res["loadsA"]["R"], 0)
        self.assertEqual(res["byTag"]["QS1"]["phase"], "RSTN")


if __name__ == "__main__":
    unittest.main()
