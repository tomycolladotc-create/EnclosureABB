import copy
import json
import os
import tempfile
import unittest
from pathlib import Path

import accesorios
import bom
import excel_equipamiento
import layout_auto
import precios
import rotulos
import rutas
import validacion


class DuctFillTests(unittest.TestCase):
    def test_parse_cable_conductors(self):
        self.assertEqual(accesorios.parse_cable_conductors("4x10+1G10"), [10.0, 10.0, 10.0, 10.0, 10.0])
        self.assertEqual(accesorios.parse_cable_conductors("3x(1x240)+1x120+1G120"), [240.0, 240.0, 240.0, 120.0, 120.0])
        self.assertEqual(accesorios.parse_cable_conductors("2x2,5+1G2,5"), [2.5, 2.5, 2.5])
        self.assertEqual(accesorios.parse_cable_conductors(""), [])

    def test_compute_duct_fill_detects_overfilled_narrow_duct(self):
        project = {
            "enclosure": {"functional": {"width": 500, "height": 500}},
            "devices": [
                {"tag": "QF1", "shell": "abb-s200-4p", "x": 100, "y": 200, "w": 70, "h": 88, "cable": "4x35+1G16"},
                {"tag": "QF2", "shell": "abb-s200-4p", "x": 180, "y": 200, "w": 70, "h": 88, "cable": "4x35+1G16"},
                {"tag": "QF3", "shell": "abb-s200-4p", "x": 260, "y": 200, "w": 70, "h": 88, "cable": "4x35+1G16"},
            ],
            "accessories": [
                {
                    "type": "wiring_duct",
                    "auto": False,
                    "manual": True,
                    "orientation": "h",
                    "x": 50,
                    "y": 150,
                    "w": 400,
                    "h": 25,
                    "sectionMm": 25,
                    "depthMm": 30,
                }
            ],
        }
        summary = accesorios.compute_duct_fill(project)
        duct = project["accessories"][0]
        self.assertEqual(duct["cableCount"], 3)
        self.assertGreater(duct["fillPct"], 50.0)
        self.assertTrue(duct["overfilled"])
        self.assertEqual(summary["overfilledCount"], 1)

    def test_compute_duct_fill_ok_for_wide_duct(self):
        project = {
            "enclosure": {"functional": {"width": 500, "height": 500}},
            "devices": [
                {"tag": "QF1", "shell": "abb-s200-2p", "x": 100, "y": 200, "w": 35, "h": 88, "cable": "2x2.5+1G2.5"},
            ],
            "accessories": [
                {
                    "type": "wiring_duct",
                    "auto": True,
                    "orientation": "h",
                    "x": 50,
                    "y": 130,
                    "w": 400,
                    "h": 60,
                    "sectionMm": 60,
                    "depthMm": 40,
                }
            ],
        }
        summary = accesorios.compute_duct_fill(project)
        duct = project["accessories"][0]
        self.assertEqual(duct["cableCount"], 1)
        self.assertLess(duct["fillPct"], 10.0)
        self.assertFalse(duct["overfilled"])
        self.assertEqual(summary["overfilledCount"], 0)


class LockEnclosureTests(unittest.TestCase):
    def test_locked_enclosure_prevents_auto_upgrade(self):
        catalog = rutas.read_json("catalogo_abb.json")
        project = rutas.read_json("ts4_topografia.json")
        small = min(
            [e for e in catalog["enclosures"] if not e.get("floorStanding")],
            key=lambda e: e["externalBody"]["width"] * e["externalBody"]["height"],
        )
        p = copy.deepcopy(project)
        p["enclosure"]["id"] = small["id"]
        p["lockEnclosure"] = True
        with self.assertRaises(ValueError) as ctx:
            layout_auto.autolayout_conforme(p, catalog)
        self.assertIn("fijado", str(ctx.exception).lower())


class RotuloProfilesTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._prev = os.environ.get("ABB_FORMATS_DIR")
        os.environ["ABB_FORMATS_DIR"] = self._tmp.name

    def tearDown(self):
        if self._prev is None:
            os.environ.pop("ABB_FORMATS_DIR", None)
        else:
            os.environ["ABB_FORMATS_DIR"] = self._prev
        self._tmp.cleanup()

    def test_save_list_delete_profiles(self):
        self.assertEqual(rotulos.list_profiles(), [])
        saved = rotulos.save_profile("Estudio Norte", {"client": "Cliente Demo", "project": "Planta Sur"}, [{"rev": "0", "date": "12/2026", "desc": "Emisión", "by": "AB"}])
        self.assertEqual(saved["id"], "estudio-norte")
        listed = rotulos.list_profiles()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["values"]["client"], "Cliente Demo")
        self.assertTrue(rotulos.delete_profile("estudio-norte"))
        self.assertEqual(rotulos.list_profiles(), [])


class ValidationAndPricingIntegrationTests(unittest.TestCase):
    def test_validate_returns_thermal_duct_fill_and_groups(self):
        catalog = rutas.read_json("catalogo_abb.json")
        rules = rutas.read_json("reglas_validacion.json")
        project = rutas.read_json("ts4_topografia.json")
        res = validacion.validate(project, catalog, rules)
        self.assertIn("thermal", res)
        self.assertIn("ductFill", res)
        self.assertIn("summaryByGroup", res)
        self.assertIn("geometric", res["summaryByGroup"])
        self.assertIn("electrical", res["summaryByGroup"])
        self.assertIsNotNone(res["thermal"]["internalTopC"])

    def test_forced_ventilation_appears_in_bom_only_when_enabled(self):
        catalog = rutas.read_json("catalogo_abb.json")
        project = copy.deepcopy(rutas.read_json("ts4_topografia.json"))
        rows_off = bom.build_bom(project, catalog)
        self.assertFalse(any(r["category"] == "Ventilación" for r in rows_off))
        project["thermal"] = {"forcedVentilation": True}
        rows_on = bom.build_bom(project, catalog)
        self.assertTrue(any(r["category"] == "Ventilación" for r in rows_on))

    def test_excel_includes_price_columns_when_prices_loaded(self):
        from io import BytesIO
        from openpyxl import load_workbook

        catalog = rutas.read_json("catalogo_abb.json")
        project = rutas.read_json("ts4_topografia.json")
        rows = bom.build_bom(project, catalog)
        first_code = next(r["code"] for r in rows if r["code"] and r["code"] != bom.MISSING)
        price_data = {"currency": "USD", "items": {first_code.upper(): {"price": 125.5, "currency": "USD", "description": ""}}}
        xlsx_bytes = excel_equipamiento.build_xlsx({"TS4": project}, catalog, mode="abb", price_data=price_data)
        wb = load_workbook(BytesIO(xlsx_bytes), data_only=False)
        ws = wb["Equipamiento eléctrico"]
        headers = [c.value for c in ws[1]]
        self.assertIn("Precio unit. (USD)", headers)
        self.assertIn("Subtotal (USD)", headers)
        self.assertEqual(ws.cell(ws.max_row, 4).value, "TOTAL ESTIMADO")


if __name__ == "__main__":
    unittest.main()
