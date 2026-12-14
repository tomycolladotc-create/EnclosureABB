"""Pruebas unitarias para precios.py (lista local de precios y comparador KD vs GD)."""
from __future__ import annotations

import copy
import io
import os
import tempfile
import unittest
from pathlib import Path

import precios
import rutas


class PreciosTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._old_env = os.environ.get("ABB_PRICES_FILE")
        self.prices_path = Path(self._tmpdir.name) / "precios_test.json"
        os.environ["ABB_PRICES_FILE"] = str(self.prices_path)

    def tearDown(self):
        if self._old_env is None:
            os.environ.pop("ABB_PRICES_FILE", None)
        else:
            os.environ["ABB_PRICES_FILE"] = self._old_env
        self._tmpdir.cleanup()

    def test_parse_price_number(self):
        self.assertEqual(precios.parse_price_number(100), 100.0)
        self.assertEqual(precios.parse_price_number(45.25), 45.25)
        self.assertEqual(precios.parse_price_number(0), 0.0)
        self.assertEqual(precios.parse_price_number("$ 1.234,50"), 1234.50)
        self.assertEqual(precios.parse_price_number("1234.50"), 1234.50)
        self.assertEqual(precios.parse_price_number("USD 45,2"), 45.2)
        self.assertEqual(precios.parse_price_number("ARS 1.250,50"), 1250.50)
        self.assertEqual(precios.parse_price_number("1,234.50"), 1234.50)
        self.assertIsNone(precios.parse_price_number(-5))
        self.assertIsNone(precios.parse_price_number("-10,50"))
        self.assertIsNone(precios.parse_price_number(True))
        self.assertIsNone(precios.parse_price_number("sin precio"))
        self.assertIsNone(precios.parse_price_number(""))
        self.assertIsNone(precios.parse_price_number(None))

    def test_load_empty_save_and_clear(self):
        empty = precios.load_prices()
        self.assertEqual(empty["currency"], "USD")
        self.assertIsNone(empty["updatedAt"])
        self.assertEqual(empty["items"], {})
        self.assertFalse(self.prices_path.exists())

        saved = precios.save_prices(
            {"2cds252001r0164": {"price": 12.5, "currency": "usd", "description": "S202 C16"}},
            currency="usd",
            source_name="manual.csv",
        )
        self.assertTrue(self.prices_path.exists())
        self.assertIn("2CDS252001R0164", saved["items"])
        self.assertIsNotNone(saved["updatedAt"])

        loaded = precios.load_prices()
        self.assertEqual(loaded["items"]["2CDS252001R0164"]["price"], 12.5)
        self.assertEqual(loaded["sourceName"], "manual.csv")

        cleared = precios.clear_prices()
        self.assertFalse(self.prices_path.exists())
        self.assertEqual(cleared["items"], {})
        self.assertIsNone(cleared["updatedAt"])

    def test_import_csv_semicolon_argentine_format(self):
        csv_text = (
            "Código;Descripción;Precio Unitario;Moneda\n"
            "2cds252001r0164;Interruptor S202 C16;$ 1.250,50;ARS\n"
            "1SDA066801R1;Tmax XT1C 160;45.200,00;ARS\n"
            "INVALIDO;Sin precio;N/A;ARS\n"
            ";Fila sin código;100,00;ARS\n"
        )
        res = precios.import_prices_bytes(csv_text.encode("utf-8-sig"), filename="lista_ar.csv")
        self.assertTrue(res["ok"])
        self.assertEqual(res["imported"], 2)
        self.assertEqual(res["skipped"], 2)
        self.assertEqual(res["currency"], "ARS")
        self.assertEqual(res["sourceName"], "lista_ar.csv")

        loaded = precios.load_prices()
        self.assertEqual(loaded["items"]["2CDS252001R0164"]["price"], 1250.5)
        self.assertEqual(loaded["items"]["1SDA066801R1"]["price"], 45200.0)
        self.assertEqual(loaded["items"]["2CDS252001R0164"]["description"], "Interruptor S202 C16")

    def test_import_csv_comma_and_english_headers(self):
        csv_text = (
            "OrderCode,Description,Unit Price\n"
            "SRN8625K,Gabinete SR2 800x600,320.75\n"
            "GD4006,Riel DIN libre,18.40\n"
        )
        res = precios.import_prices_bytes(csv_text.encode("latin-1"), filename="abb_usd.csv", default_currency="USD")
        self.assertTrue(res["ok"])
        self.assertEqual(res["imported"], 2)
        self.assertEqual(res["skipped"], 0)
        self.assertEqual(res["currency"], "USD")
        self.assertEqual(res["data"]["items"]["SRN8625K"]["price"], 320.75)
        self.assertEqual(res["data"]["items"]["GD4006"]["price"], 18.4)

    def test_import_csv_errors(self):
        with self.assertRaises(ValueError):
            precios.import_prices_bytes(b"", filename="vacio.csv")
        with self.assertRaises(ValueError):
            precios.import_prices_bytes(b"ColA;ColB\n1;2\n", filename="malas_cols.csv")
        with self.assertRaises(ValueError):
            precios.import_prices_bytes(b"Codigo;Precio\nABC;invalido\n", filename="sin_validos.csv")

    def test_import_xlsx_in_memory(self):
        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["Lista de precios ABB 2026"])
        ws.append(["Artículo", "Detalle", "Lista", "Divisa"])
        ws.append(["1STQ008042A0000", "Riel PDRS0600", 24.5, "USD"])
        ws.append(["1STQ002097B0000", "Kit PHDX1401", "USD 89,90", "USD"])
        ws.append(["SIN_PRECIO", "Vacío", None, "USD"])

        buf = io.BytesIO()
        wb.save(buf)
        wb.close()

        res = precios.import_prices_bytes(buf.getvalue(), filename="precios_abb.xlsx")
        self.assertTrue(res["ok"])
        self.assertEqual(res["imported"], 2)
        self.assertEqual(res["skipped"], 1)
        self.assertEqual(res["currency"], "USD")

        loaded = precios.load_prices()
        self.assertEqual(loaded["items"]["1STQ008042A0000"]["price"], 24.5)
        self.assertEqual(loaded["items"]["1STQ002097B0000"]["price"], 89.9)
        self.assertEqual(loaded["items"]["1STQ002097B0000"]["description"], "Kit PHDX1401")

    def test_apply_prices_to_bom_does_not_mutate(self):
        bom_rows = [
            {"category": "Equipo", "code": "2CDS252001R0164", "description": "S202 C16", "quantity": 3, "unit": "u"},
            {"category": "Montaje DIN", "code": "GD4006", "description": "Riel DIN", "quantity": 2, "unit": "u"},
            {"category": "Accesorio", "code": "FALTA CÓDIGO", "description": "Sin código", "quantity": 1, "unit": "u"},
        ]
        original_snapshot = copy.deepcopy(bom_rows)
        price_data = {
            "currency": "USD",
            "updatedAt": "2026-12-14T20:00:00+00:00",
            "sourceName": "lista.csv",
            "items": {
                "2CDS252001R0164": {"price": 15.5, "currency": "USD", "description": "S202 C16"},
            },
        }

        enriched, summary = precios.apply_prices_to_bom(bom_rows, price_data=price_data)
        self.assertEqual(bom_rows, original_snapshot)
        self.assertNotIn("unitPrice", bom_rows[0])

        self.assertEqual(enriched[0]["unitPrice"], 15.5)
        self.assertEqual(enriched[0]["subtotal"], 46.5)
        self.assertEqual(enriched[0]["currency"], "USD")
        self.assertIsNone(enriched[1]["unitPrice"])
        self.assertIsNone(enriched[1]["subtotal"])
        self.assertIsNone(enriched[2]["unitPrice"])

        self.assertTrue(summary["loaded"])
        self.assertEqual(summary["totalCost"], 46.5)
        self.assertEqual(summary["pricedRows"], 1)
        self.assertEqual(summary["missingRows"], 2)
        self.assertEqual(summary["missingCodes"], ["GD4006"])
        self.assertEqual(summary["sourceName"], "lista.csv")

    def test_compare_layouts_on_ts4(self):
        project = rutas.read_json("ts4_topografia.json")
        catalog = rutas.read_json("catalogo_abb.json")

        comp = precios.compare_layouts(project, catalog)
        self.assertIn("kd", comp)
        self.assertIn("free", comp)
        self.assertFalse(comp["pricesLoaded"])
        self.assertIsInstance(comp["recommendation"], str)
        self.assertTrue(len(comp["recommendation"]) > 10)

        for key in ("kd", "free"):
            opt = comp[key]
            self.assertTrue(opt["ok"], f"Opción {key} falló: {opt.get('error')}")
            self.assertIsNotNone(opt["enclosureId"])
            self.assertIsNotNone(opt["enclosureLabel"])
            self.assertGreater(opt["widthMm"], 0)
            self.assertGreater(opt["heightMm"], 0)
            self.assertGreater(opt["areaMm2"], 0)
            self.assertIsNone(opt["totalCost"])

        # Ahora con precios cargados para al menos un código presente en el armado KD.
        from bom import build_bom
        from layout_auto import autolayout_conforme

        kd_proj, _ = autolayout_conforme(project, catalog, free_rails=False)
        sample_rows = build_bom(kd_proj, catalog)
        first_code = next(
            r["code"]
            for r in sample_rows
            if r.get("code") and r["code"] != precios.MISSING_CODE
        )
        precios.save_prices({first_code: {"price": 100.0, "currency": "USD", "description": "Test"}})

        comp_priced = precios.compare_layouts(project, catalog)
        self.assertTrue(comp_priced["pricesLoaded"])
        self.assertIsNotNone(comp_priced["kd"]["totalCost"])
        self.assertIsNotNone(comp_priced["free"]["totalCost"])
        self.assertGreaterEqual(comp_priced["kd"]["pricedRows"], 1)


if __name__ == "__main__":
    unittest.main()
