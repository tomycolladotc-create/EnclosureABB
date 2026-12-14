"""Pruebas unitarias para los módulos P4.12, P4.13 y P4.14.

- P4.12: importador_tabla.py (importación CSV/XLSX sin e-Design, mínimo 2P, plantilla CSV)
- P4.13: actualizador.py (parse_semver, consulta simulada a GitHub Releases y fallback offline)
- P4.14: checklist_normativo.py (checklist normativo estructurado y Acta PDF A4)
"""
from __future__ import annotations

import io
import json
import unittest
import urllib.error
from unittest import mock

import actualizador
import checklist_normativo
import importador_tabla
import proyectos
import rutas


class TestImportadorTabla(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = rutas.read_json("catalogo_abb.json")

    def test_sample_template_csv_and_roundtrip(self):
        raw = importador_tabla.sample_template_csv()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "La plantilla CSV debe incluir BOM UTF-8.")
        res = importador_tabla.import_circuits_bytes(raw, "plantilla.csv", self.catalog, board_name="TS-PRUEBA")
        self.assertEqual(res["imported"], 5)
        proj = res["project"]
        self.assertEqual(proj["project"], "TS-PRUEBA")
        self.assertEqual(len(proj["devices"]), 5)
        for key in proyectos.TEMPLATE_CONTENT_KEYS:
            if key != "source":
                self.assertNotIn(key, proj)
        for dev in proj["devices"]:
            self.assertGreaterEqual(dev["poles"], 2)
            self.assertTrue(dev.get("shell"))
            self.assertTrue(dev.get("orderCode"))

    def test_csv_1p_upgraded_to_2p_and_latin1_comma(self):
        csv_text = (
            "Circuito,Descripción,Tipo,Polos,In,Curva,Icu,Cable,Longitud\n"
            "C1,Iluminación pasillo,Termo,1P,10,C,6,2x1.5+1G1.5,18\n"
            "C2,Bomba trifásica,MCB,4P,20,C,10,4x4+1G4,30\n"
            "ID1,Diferencial general,Dif,2P,25,AC,,2x4+1G4,2\n"
        )
        res = importador_tabla.import_circuits_bytes(
            csv_text.encode("latin-1"), "circuitos_obra.csv", self.catalog
        )
        self.assertEqual(res["imported"], 3)
        devs = res["project"]["devices"]
        self.assertEqual(res["project"]["project"], "circuitos_obra")
        # 1P promovido a 2P (1P+N) con advertencia
        self.assertEqual(devs[0]["poles"], 2)
        self.assertEqual(devs[0]["cable"], "2x1.5+1G1.5")
        self.assertEqual(devs[0]["cableLengthM"], 18.0)
        self.assertTrue(any("1P" in w and "2P" in w for w in res["warnings"]), res["warnings"])
        # 4P MCB y 2P RCD
        self.assertEqual(devs[1]["poles"], 4)
        self.assertEqual(devs[2]["poles"], 2)
        self.assertTrue(devs[2]["model"].startswith("F202"))

    def test_xlsx_import_flexible_columns(self):
        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["Circuit", "Carga", "Type", "Poles", "Amperes", "Curve", "kA", "Cable", "Largo (m)"])
        ws.append(["C10", "Toma taller", "MCB", "1P+N", 16, "C", 6, "2x2,5+1G2,5", 25])
        ws.append(["C11", "Alimentación máquina", "MCCB", "4P", 100, "TMD", 25, "4x25+1G16", 40])
        ws.append(["S1", "Corte general", "Seccionador", "3P", 63, "", "", "3x16+1G16", 5])
        buf = io.BytesIO()
        wb.save(buf)
        wb.close()

        res = importador_tabla.import_circuits_bytes(buf.getvalue(), "listado.xlsx", self.catalog, board_name="TG-XLSX")
        self.assertEqual(res["imported"], 3)
        devs = res["project"]["devices"]
        self.assertEqual(devs[0]["poles"], 2)
        self.assertEqual(devs[1]["poles"], 4)
        self.assertIn("XT", devs[1]["model"].upper())
        self.assertEqual(devs[2]["poles"], 3)
        self.assertTrue(devs[2]["model"].upper().startswith("OT"))

    def test_fallback_shell_when_no_catalog_match(self):
        minimal_catalog = {
            "scope": {"minPoles": 2},
            "deviceShells": [
                {"id": "abb-s200-2p", "width": 35, "height": 88, "mounting": "din"},
                {"id": "abb-s200-4p", "width": 70, "height": 88, "mounting": "din"},
            ],
            "series": [],
            "importRules": {},
        }
        csv_bytes = "Circuito;Polos;In;Tipo\nC1;1P;16;MCB\nC2;4P;32;MCB\n".encode("utf-8")
        res = importador_tabla.import_circuits_bytes(csv_bytes, "min.csv", minimal_catalog)
        self.assertEqual(res["imported"], 2)
        devs = res["project"]["devices"]
        self.assertEqual(devs[0]["shell"], "abb-s200-2p")
        self.assertEqual(devs[0]["poles"], 2)
        self.assertEqual(devs[1]["shell"], "abb-s200-4p")
        self.assertIn("aproximado", devs[0]["status"].lower())


class TestActualizador(unittest.TestCase):
    def test_parse_semver(self):
        self.assertEqual(actualizador.parse_semver("v1.0.4"), (1, 0, 4))
        self.assertEqual(actualizador.parse_semver("1.0.3"), (1, 0, 3))
        self.assertEqual(actualizador.parse_semver("V2.10.0-beta.1"), (2, 10, 0))
        self.assertEqual(actualizador.parse_semver(""), (0, 0, 0))

    def test_check_latest_release_update_available(self):
        payload = json.dumps({
            "tag_name": "v1.1.0",
            "html_url": "https://github.com/tomycolladotc-create/EnclosureABB/releases/tag/v1.1.0",
            "published_at": "2026-12-14T18:00:00Z",
            "body": "Mejoras P4.",
        }).encode("utf-8")

        fake_resp = mock.MagicMock()
        fake_resp.read.return_value = payload
        fake_resp.__enter__.return_value = fake_resp
        fake_resp.__exit__.return_value = False

        with mock.patch("urllib.request.urlopen", return_value=fake_resp) as mocked:
            res = actualizador.check_latest_release(current="1.0.3", timeout=2.0)

        self.assertTrue(res["checked"])
        self.assertTrue(res["updateAvailable"])
        self.assertEqual(res["currentVersion"], "1.0.3")
        self.assertEqual(res["latestVersion"], "1.1.0")
        self.assertIn("releases/tag/v1.1.0", res["releaseUrl"])
        self.assertEqual(res["notes"], "Mejoras P4.")
        req = mocked.call_args[0][0]
        self.assertEqual(req.get_header("User-agent"), "EnclosureABB")

    def test_check_latest_release_same_version(self):
        payload = json.dumps({"tag_name": "v1.0.3", "html_url": "https://example.com", "published_at": "", "body": ""}).encode("utf-8")
        fake_resp = mock.MagicMock()
        fake_resp.read.return_value = payload
        fake_resp.__enter__.return_value = fake_resp
        fake_resp.__exit__.return_value = False

        with mock.patch("urllib.request.urlopen", return_value=fake_resp):
            res = actualizador.check_latest_release(current="1.0.3")
        self.assertTrue(res["checked"])
        self.assertFalse(res["updateAvailable"])

    def test_check_latest_release_offline_never_raises(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("sin conexión")):
            res = actualizador.check_latest_release(current="1.0.3", timeout=1.0)
        self.assertFalse(res["checked"])
        self.assertFalse(res["updateAvailable"])
        self.assertEqual(res["currentVersion"], "1.0.3")
        self.assertIn("error", res)
        self.assertTrue(res["error"])


class TestChecklistNormativo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = rutas.read_json("catalogo_abb.json")
        cls.project = rutas.read_json("ts4_topografia.json")

    def test_build_checklist_structure_and_counts(self):
        res = checklist_normativo.build_checklist(self.project, self.catalog)
        self.assertEqual(res["board"], self.project["project"])
        self.assertTrue(res["enclosure"])
        self.assertIsInstance(res["ok"], bool)
        items = res["items"]
        self.assertGreaterEqual(len(items), 10)

        valid_states = {
            checklist_normativo.STATUS_OK,
            checklist_normativo.STATUS_OBS,
            checklist_normativo.STATUS_FAIL,
            checklist_normativo.STATUS_MANUAL,
        }
        for item in items:
            for key in ("id", "norma", "clausula", "descripcion", "estado", "detalle"):
                self.assertIn(key, item)
            self.assertIn(item["estado"], valid_states)

        summary = res["summary"]
        total = summary["cumple"] + summary["observacion"] + summary["noCumple"] + summary["porVerificar"]
        self.assertEqual(total, len(items))
        self.assertEqual(res["ok"], summary["noCumple"] == 0)
        ids = {it["id"] for it in items}
        self.assertIn("termico-iec61439", ids)
        self.assertIn("validacion-geometria", ids)
        self.assertIn("norm-pe-barra", ids)

    def test_build_checklist_pdf_valid_document(self):
        import pymupdf

        pdf_bytes = checklist_normativo.build_checklist_pdf(self.project, self.catalog)
        self.assertIsInstance(pdf_bytes, bytes)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))
        self.assertGreater(len(pdf_bytes), 1500)

        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            self.assertGreaterEqual(len(doc), 1)
            full_text = "\n".join(page.get_text() for page in doc)
            self.assertIn("ACTA / CHECKLIST", full_text)
            self.assertIn(self.project["project"], full_text)
            self.assertIn("AEA 90364", full_text)
        finally:
            doc.close()


if __name__ == "__main__":
    unittest.main()
