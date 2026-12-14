"""Pruebas unitarias del módulo de cálculo térmico (IEC 61439-1 / IEC TR 60890)."""
from __future__ import annotations

import copy
import unittest

import rutas
import termico


def _base_project(
    *,
    width: float = 600,
    height: float = 1000,
    depth: float = 250,
    floor_standing: bool = False,
    devices: list[dict] | None = None,
    thermal: dict | None = None,
) -> dict:
    proj = {
        "project": "TABLERO PRUEBA",
        "enclosure": {
            "id": "sr2-test",
            "floorStanding": floor_standing,
            "externalBody": {"width": width, "height": height, "depth": depth},
            "functional": {"width": width - 40, "height": height - 40, "depth": depth},
        },
        "devices": devices if devices is not None else [],
    }
    if thermal is not None:
        proj["thermal"] = thermal
    return proj


class TestTermico(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = rutas.read_json("catalogo_abb.json")
        cls.thermal_data = termico.load_thermal_data()

    def test_normal_board_ok(self):
        devices = [
            {"tag": "QM1", "circuit": "", "model": "XT1C 160 TMD 80-800", "poles": 4, "marking": {"In": "80"}},
            {"tag": "QF1", "circuit": "C1", "model": "S203M-C16", "poles": 3, "marking": {"In": "16"}},
            {"tag": "QF2", "circuit": "C2", "model": "S203M-C25", "poles": 3, "marking": {"In": "25"}},
            {"tag": "QF3", "circuit": "C3", "model": "S201M-C16 NA", "poles": 2, "marking": {"In": "16"}},
            {"tag": "QF4", "circuit": "C4", "model": "F204 AC-40/0,03", "poles": 4, "marking": {"In": "40"}},
        ]
        proj = _base_project(width=600, height=1000, depth=250, devices=devices)
        res = termico.analyze_thermal(proj, self.catalog, self.thermal_data)

        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["ambientC"], 35.0)
        self.assertEqual(res["maxInternalC"], 55.0)
        self.assertEqual(res["maxDeltaTK"], 20.0)
        self.assertEqual(res["mounting"], "wall_surface")
        self.assertEqual(res["rdf"], 0.8)  # 4 circuitos de salida -> IEC 61439-1 Tabla 101
        self.assertFalse(res["needsVentilation"])
        self.assertFalse(res["forcedVentilation"])
        self.assertIsNone(res["recommendedKit"])
        self.assertGreater(res["coolingAreaM2"], 0)
        self.assertGreater(res["rawLossW"], 0)
        self.assertGreater(res["effectiveLossW"], 0)
        self.assertLess(res["internalTopC"], res["maxInternalC"])
        self.assertEqual(len(res["deviceLosses"]), 5)
        self.assertIn("Térmico OK", res["summary"])
        self.assertEqual(termico.ventilation_bom_items(proj, self.catalog, self.thermal_data), [])

    def test_high_load_recessed_board_overload_and_forced_ventilation(self):
        # Gabinete compacto embutido en pared con fuerte disipación -> sobrecarga natural
        devices = [
            {"tag": "QM1", "circuit": "", "model": "T4S 320 PR221DS-LS/I 320A", "poles": 4, "marking": {"In": "320"}},
            {"tag": "QF1", "circuit": "C1", "model": "XT3S 250 TMD 250-2500", "poles": 4, "marking": {"In": "250"}},
            {"tag": "QF2", "circuit": "C2", "model": "XT3S 250 TMD 200-2000", "poles": 4, "marking": {"In": "200"}},
            {"tag": "QF3", "circuit": "C3", "model": "XT1S 160 TMD 160-1600", "poles": 4, "marking": {"In": "160"}},
        ]
        proj_nat = _base_project(
            width=600,
            height=800,
            depth=250,
            devices=devices,
            thermal={"mounting": "wall_flush", "forcedVentilation": False},
        )
        res_nat = termico.analyze_thermal(proj_nat, self.catalog, self.thermal_data)

        self.assertFalse(res_nat["ok"])
        self.assertEqual(res_nat["status"], "overload")
        self.assertTrue(res_nat["needsVentilation"])
        self.assertFalse(res_nat["forcedVentilation"])
        self.assertIsNotNone(res_nat["recommendedKit"])
        self.assertGreater(res_nat["internalTopC"], res_nat["maxInternalC"])
        self.assertIn("Sobrecarga térmica", res_nat["summary"])
        # Sin forcedVentilation=True no agrega ítems de ventilación a la BOM
        self.assertEqual(termico.ventilation_bom_items(proj_nat, self.catalog, self.thermal_data), [])

        # Activando ventilación forzada baja la temperatura y genera renglones de BOM
        proj_vent = copy.deepcopy(proj_nat)
        proj_vent["thermal"]["forcedVentilation"] = True
        res_vent = termico.analyze_thermal(proj_vent, self.catalog, self.thermal_data)

        self.assertTrue(res_vent["forcedVentilation"])
        self.assertLess(res_vent["deltaTK"], res_nat["deltaTK"])
        self.assertLess(res_vent["internalTopC"], res_nat["internalTopC"])
        self.assertTrue(res_vent["ok"])
        self.assertLessEqual(res_vent["internalTopC"], res_vent["maxInternalC"])
        self.assertIsNotNone(res_vent["recommendedKit"])

        bom_items = termico.ventilation_bom_items(proj_vent, self.catalog, self.thermal_data)
        self.assertGreaterEqual(len(bom_items), 1)
        for item in bom_items:
            self.assertEqual(item["category"], "Ventilación")
            self.assertEqual(item["status"], "genérico")
            self.assertGreaterEqual(item["quantity"], 1)
            self.assertTrue(item["description"])

    def test_mounting_factors_wall_flush_hotter_than_wall_surface(self):
        devices = [
            {"tag": "QM1", "circuit": "", "model": "XT1S 160 TMD 125-1250", "poles": 4, "marking": {"In": "125"}},
            {"tag": "QF1", "circuit": "C1", "model": "S804N-C32", "poles": 4, "marking": {"In": "32"}},
            {"tag": "QF2", "circuit": "C2", "model": "S804N-C32", "poles": 4, "marking": {"In": "32"}},
        ]
        p_surface = _base_project(width=600, height=1000, depth=250, devices=devices, thermal={"mounting": "wall_surface"})
        p_flush = _base_project(width=600, height=1000, depth=250, devices=devices, thermal={"mounting": "wall_flush"})

        r_surface = termico.analyze_thermal(p_surface, self.catalog, self.thermal_data)
        r_flush = termico.analyze_thermal(p_flush, self.catalog, self.thermal_data)

        self.assertLess(r_flush["coolingAreaM2"], r_surface["coolingAreaM2"])
        self.assertGreater(r_flush["deltaTK"], r_surface["deltaTK"])
        self.assertGreater(r_flush["internalTopC"], r_surface["internalTopC"])
        self.assertEqual(r_flush["mountingLabel"], "Embutido en pared")
        self.assertEqual(r_surface["mountingLabel"], "Adosado a pared")

        # Gabinete de piso sin mounting explícito -> floor_wall por defecto, y floor_free enfría más
        p_floor_default = _base_project(width=1000, height=2000, depth=500, floor_standing=True, devices=devices)
        p_floor_free = _base_project(
            width=1000, height=2000, depth=500, floor_standing=True, devices=devices, thermal={"mounting": "floor_free"}
        )
        r_floor_default = termico.analyze_thermal(p_floor_default, self.catalog, self.thermal_data)
        r_floor_free = termico.analyze_thermal(p_floor_free, self.catalog, self.thermal_data)
        self.assertEqual(r_floor_default["mounting"], "floor_wall")
        self.assertGreater(r_floor_free["coolingAreaM2"], r_floor_default["coolingAreaM2"])
        self.assertLess(r_floor_free["deltaTK"], r_floor_default["deltaTK"])

    def test_fallback_for_unknown_family_and_rdf_scaling(self):
        devices = [
            {"tag": "QF1", "circuit": "C1", "model": "MARCA-X 63A", "poles": 3, "marking": {"In": "63"}},
            {"tag": "QF2", "circuit": "C2", "model": "MARCA-X 63A", "poles": 3, "marking": {"In": "63"}},
        ]
        proj = _base_project(devices=devices)
        res = termico.analyze_thermal(proj, self.catalog, self.thermal_data)

        self.assertEqual(res["rdf"], 0.9)  # 2 salidas -> RDF 0.9
        self.assertEqual(len(res["deviceLosses"]), 2)
        for loss in res["deviceLosses"]:
            self.assertEqual(loss["status"], "estimado-por-calibre")
            self.assertGreater(loss["watts"], 0)
        # P_eff = rawLossW * RDF^2 * internalWiringFactor (sin interruptor general separado)
        expected_eff = round(res["rawLossW"] * (0.9 ** 2) * self.thermal_data["defaults"]["internalWiringFactor"], 2)
        self.assertAlmostEqual(res["effectiveLossW"], expected_eff, places=2)

    def test_real_ts4_project_smoke(self):
        ts4 = rutas.read_json("proyectos/ts4-port-11-12-13-14.json")
        res = termico.analyze_thermal(ts4, self.catalog, self.thermal_data)

        required_keys = {
            "ok",
            "status",
            "ambientC",
            "maxInternalC",
            "maxDeltaTK",
            "deltaTK",
            "internalTopC",
            "mounting",
            "mountingLabel",
            "coolingAreaM2",
            "rawLossW",
            "effectiveLossW",
            "rdf",
            "needsVentilation",
            "forcedVentilation",
            "recommendedKit",
            "deviceLosses",
            "summary",
        }
        self.assertTrue(required_keys.issubset(res.keys()))
        self.assertEqual(len(res["deviceLosses"]), len(ts4.get("devices", [])) + len(ts4.get("devicesNotDrawn", [])))
        self.assertGreater(res["rawLossW"], 0)
        self.assertGreater(res["coolingAreaM2"], 0)
        self.assertEqual(res["mounting"], "wall_surface")
        self.assertEqual(res["rdf"], 0.6)  # 11 circuitos de salida
        self.assertIn(res["status"], ("ok", "warning", "overload"))
        self.assertEqual(termico.ventilation_bom_items(ts4, self.catalog, self.thermal_data), [])


if __name__ == "__main__":
    unittest.main()
