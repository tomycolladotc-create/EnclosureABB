"""Pruebas unitarias de borneras de salida (P2.6) y exportación de etiquetas/marcadores (P2.8)."""
from __future__ import annotations

import copy
import csv
import io
import unittest

import borneras
import rutas
from etiquetas import label_boxes

CAT = rutas.read_json("catalogo_abb.json")
SHELLS = {s["id"]: s for s in CAT["deviceShells"]}
LABEL_RULES = rutas.read_json("reglas_layout.json")["labels"]


def _dev(tag, model, shell, circuit=None, poles=2, x=20, y=100, cable=None, destination=None):
    s = SHELLS[shell]
    w = s["width"] if not s.get("poleModule") else s["poleModule"]["width"] * poles
    d = {
        "tag": tag,
        "model": model,
        "shell": shell,
        "circuit": circuit,
        "poles": poles,
        "x": x,
        "y": y,
        "w": w,
        "h": s["height"],
        "marking": {},
    }
    if cable is not None:
        d["cable"] = cable
    if destination is not None:
        d["destination"] = destination
    return d


def _sample_project(devices, name="TS-PRUEBA", terminal_block=None, body_width=400, body_height=600):
    base = rutas.read_json("ts4_topografia.json")
    proj = {
        "project": name,
        "enclosure": copy.deepcopy(base["enclosure"]),
        "devices": devices,
        "accessories": [],
    }
    proj["enclosure"]["externalBody"] = {"width": body_width, "height": body_height, "depth": 200}
    if terminal_block is not None:
        proj["terminalBlock"] = terminal_block
    return proj


class TestSelectTerminal(unittest.TestCase):
    def test_elige_borne_mas_chico_que_cubre_la_seccion(self):
        self.assertEqual(borneras.select_terminal(1.5)["model"], "ZS4")
        self.assertEqual(borneras.select_terminal(2.5)["model"], "ZS4")
        self.assertEqual(borneras.select_terminal(4)["model"], "ZS4")
        self.assertEqual(borneras.select_terminal(6)["model"], "ZS6")
        self.assertEqual(borneras.select_terminal(10)["model"], "ZS10")
        self.assertEqual(borneras.select_terminal(16)["model"], "ZS16")
        self.assertEqual(borneras.select_terminal(25)["model"], "ZS35")
        self.assertEqual(borneras.select_terminal(35)["model"], "ZS35")
        self.assertEqual(borneras.select_terminal(70)["model"], "ZS70")

    def test_seccion_mayor_a_70_devuelve_zs70_con_aviso(self):
        spec = borneras.select_terminal(95)
        self.assertEqual(spec["model"], "ZS70")
        self.assertTrue(spec.get("oversized"))


class TestTerminalSchedule(unittest.TestCase):
    def test_planilla_con_cables_cargados(self):
        devs = [
            _dev("QS1", "S804S-C100", "abb.s804n.4p.front", circuit=None, poles=4, x=20, y=220),
            _dev("QF1", "S202-C16", "abb.s200m.1p.front", circuit="C1-ILUM", poles=2, x=20, y=100,
                 cable="2x2,5+1G2,5", destination="Iluminación nave"),
            _dev("QF2", "S204-C40", "abb.s200m.1p.front", circuit="C2-FUERZA", poles=4, x=80, y=100,
                 cable="4x10+1G10", destination="Bomba 1"),
        ]
        proj = _sample_project(devs)
        sched = borneras.build_terminal_schedule(proj, CAT)

        rows = sched["rows"]
        # QS1 (general) queda afuera; C1 aporta 3 bornes (L1, N, PE) y C2 aporta 5 (L1, L2, L3, N, PE)
        self.assertEqual(len(rows), 8)
        self.assertEqual([r["terminalNo"] for r in rows], [f"X1:{i}" for i in range(1, 9)])
        self.assertEqual([r["pole"] for r in rows[:3]], ["L1", "N", "PE"])
        self.assertEqual([r["pole"] for r in rows[3:]], ["L1", "L2", "L3", "N", "PE"])

        # Modelos y códigos correctos (fase vs PE)
        self.assertEqual(rows[0]["terminalModel"], "ZS4")
        self.assertEqual(rows[0]["orderCode"], borneras.TERMINAL_SIZES[2.5]["orderCode"])
        self.assertEqual(rows[2]["terminalModel"], "ZS4-PE")
        self.assertEqual(rows[2]["orderCode"], borneras.TERMINAL_SIZES[2.5]["peCode"])
        self.assertEqual(rows[3]["terminalModel"], "ZS10")
        self.assertEqual(rows[7]["terminalModel"], "ZS10-PE")
        self.assertEqual(rows[0]["destination"], "Iluminación nave")
        self.assertEqual(rows[3]["destination"], "Bomba 1")

        # Resumen y ancho total: 3*5.2 + 5*8.0 + 2*10.0 (BAM4) + 2*2.2 (ES4, dos grupos: ZS4 y ZS10)
        self.assertEqual(sched["summary"], {"ZS4": 2, "ZS4-PE": 1, "ZS10": 4, "ZS10-PE": 1})
        self.assertEqual(sched["sectionGroups"], 2)
        expected_w = round(3 * 5.2 + 5 * 8.0 + 2 * 10.0 + 2 * 2.2, 1)
        self.assertEqual(sched["totalWidthMm"], expected_w)

    def test_planilla_sin_cables_usa_polos_mas_pe_de_2_5(self):
        devs = [
            _dev("QS1", "S804S-C100", "abb.s804n.4p.front", circuit=None, poles=4, x=20, y=220),
            _dev("QF1", "S202-C16", "abb.s200m.1p.front", circuit="TOMAS", poles=2, x=20, y=100),
            _dev("QF2", "S203-C25", "abb.s200m.1p.front", circuit="MOTOR", poles=3, x=80, y=100),
        ]
        proj = _sample_project(devs)
        sched = borneras.build_terminal_schedule(proj, CAT)

        rows = sched["rows"]
        # QF1 (2P + PE = 3) + QF2 (3P + PE = 4) = 7 bornes de 2.5 mm²
        self.assertEqual(len(rows), 7)
        self.assertTrue(all(r["sectionMm2"] == 2.5 for r in rows))
        self.assertEqual([r["pole"] for r in rows[:3]], ["L1", "N", "PE"])
        self.assertEqual([r["pole"] for r in rows[3:]], ["L1", "L2", "L3", "PE"])
        self.assertEqual(sched["summary"], {"ZS4": 5, "ZS4-PE": 2})
        self.assertEqual(sched["sectionGroups"], 1)
        expected_w = round(7 * 5.2 + 2 * 10.0 + 1 * 2.2, 1)
        self.assertEqual(sched["totalWidthMm"], expected_w)


class TestTerminalBomItems(unittest.TestCase):
    def setUp(self):
        self.devs = [
            _dev("QS1", "S804S-C100", "abb.s804n.4p.front", circuit=None, poles=4, x=20, y=220),
            _dev("QF1", "S202-C16", "abb.s200m.1p.front", circuit="C1", poles=2, x=20, y=100, cable="2x2.5+1G2.5"),
            _dev("QF2", "S204-C32", "abb.s200m.1p.front", circuit="C2", poles=4, x=80, y=100, cable="4x6+1G6"),
        ]

    def test_deshabilitada_no_genera_renglones(self):
        self.assertEqual(borneras.terminal_bom_items(_sample_project(self.devs), CAT), [])
        self.assertEqual(borneras.terminal_bom_items(_sample_project(self.devs, terminal_block={"enabled": False}), CAT), [])

    def test_habilitada_agrupa_potencia_pe_topes_y_tapas(self):
        proj = _sample_project(self.devs, terminal_block={"enabled": True})
        items = borneras.terminal_bom_items(proj, CAT)
        self.assertTrue(all(it["category"] == "Bornera de salida" for it in items))
        by_code = {it["code"]: it for it in items}
        # Potencia: 2x ZS4 + 4x ZS6
        self.assertEqual(by_code[borneras.TERMINAL_SIZES[2.5]["orderCode"]]["quantity"], 2)
        self.assertEqual(by_code[borneras.TERMINAL_SIZES[6]["orderCode"]]["quantity"], 4)
        # Tierra: 1x ZS4-PE + 1x ZS6-PE
        self.assertEqual(by_code[borneras.TERMINAL_SIZES[2.5]["peCode"]]["quantity"], 1)
        self.assertEqual(by_code[borneras.TERMINAL_SIZES[6]["peCode"]]["quantity"], 1)
        # Topes finales (2) y tapas finales (2 grupos de sección: ZS4 y ZS6)
        self.assertEqual(by_code[borneras.END_STOP["orderCode"]]["quantity"], 2)
        self.assertEqual(by_code[borneras.END_PLATE["orderCode"]]["quantity"], 2)


class TestLabelsExport(unittest.TestCase):
    def setUp(self):
        self.devs = [
            _dev("QS1", "S804S-C100", "abb.s804n.4p.front", circuit=None, poles=4, x=20, y=220),
            _dev("QF1", "S202-C16", "abb.s200m.1p.front", circuit="C1-ILUM", poles=2, x=20, y=100,
                 cable="2x2.5+1G2.5", destination="Iluminación oficina"),
            _dev("QF2", "S204-C40", "abb.s200m.1p.front", circuit="C2-AIRE", poles=4, x=80, y=100,
                 cable="4x10+1G10", destination="Equipo HVAC"),
        ]
        # Puerta ancha (600 mm -> placa ~280 mm > 180 mm) para probar también el escalado en PDF
        self.proj = _sample_project(self.devs, name="TS-OFICINA", body_width=600, body_height=800)
        self.projects = {"TS-OFICINA": self.proj}

    def test_csv_utf8_sig_con_los_tres_tipos(self):
        raw = borneras.build_labels_csv(self.projects, CAT)
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        text = raw.decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(text), delimiter=";"))
        header = rows[0]
        self.assertEqual(header, ["Tablero", "Tipo", "Equipo / Tag", "Texto", "Detalle / Cable",
                                  "Cantidad", "Ancho (mm)", "Alto (mm)", "Letra (mm)"])

        body = rows[1:]
        tipos = {r[1] for r in body}
        self.assertEqual(tipos, {"Placa puerta", "Portaetiqueta", "Marcador cable"})

        # Placa puerta
        puerta = [r for r in body if r[1] == "Placa puerta"]
        self.assertEqual(len(puerta), 1)
        self.assertEqual(puerta[0][3], "TS-OFICINA")

        # Portaetiquetas coinciden con etiquetas.label_boxes
        strips = [r for r in body if r[1] == "Portaetiqueta"]
        expected_boxes = label_boxes(self.devs, self.proj["enclosure"]["functional"]["width"], LABEL_RULES)
        self.assertEqual(len(strips), len(self.devs))
        for row, box in zip(strips, expected_boxes):
            self.assertEqual(float(row[6]), round(box["w"], 1))
            self.assertEqual(float(row[7]), float(LABEL_RULES["heightMm"]))
            self.assertEqual(float(row[8]), round(box["font"], 1))

        # Marcadores de cable: 2 por cable (ambos extremos), origen -> destino + cable
        markers = [r for r in body if r[1] == "Marcador cable"]
        self.assertEqual(len(markers), 2)
        self.assertTrue(all(r[5] == "2" for r in markers))
        self.assertIn("TS-OFICINA / C1-ILUM -> Iluminación oficina", markers[0][3])
        self.assertIn("2x2.5+1G2.5", markers[0][4])

    def test_pdf_valido_a4_con_texto_y_escala(self):
        import pymupdf as fitz

        pdf_bytes = borneras.build_labels_pdf(self.projects, CAT)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))
        self.assertGreater(len(pdf_bytes), 500)

        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            self.assertGreaterEqual(len(doc), 1)
            page = doc[0]
            # A4: ~595 x 842 pt
            self.assertAlmostEqual(page.rect.width, 210.0 * 72.0 / 25.4, delta=1.0)
            self.assertAlmostEqual(page.rect.height, 297.0 * 72.0 / 25.4, delta=1.0)
            full_text = "\n".join(p.get_text("text") for p in doc)
            self.assertIn("TS-OFICINA", full_text)
            self.assertIn("C1-ILUM", full_text)
            self.assertIn("Iluminación oficina", full_text)
            self.assertIn("2x2.5+1G2.5", full_text)
            self.assertIn("Escala 1:", full_text)
        finally:
            doc.close()


if __name__ == "__main__":
    unittest.main()
