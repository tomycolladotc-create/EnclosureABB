import unittest

import puerta


def _sample_project(width=600, height=800):
    return {
        "project": "TS-TEST",
        "enclosure": {
            "externalBody": {"width": width, "height": height, "depth": 250},
        },
        "doorElements": [],
    }


class TestDoorCatalogAndColors(unittest.TestCase):
    def test_load_door_catalog_structure(self):
        cat = puerta.load_door_catalog()
        self.assertEqual(cat["schemaVersion"], 1)

        colors = {c["id"]: c for c in cat["pilotColors"]}
        self.assertEqual(
            set(colors.keys()),
            {"rojo", "verde", "ambar", "azul", "blanco"},
        )
        self.assertEqual(colors["rojo"]["hex"], "#d92d20")
        self.assertEqual(colors["verde"]["hex"], "#16a34a")
        self.assertEqual(colors["ambar"]["hex"], "#eab308")
        self.assertEqual(colors["azul"]["hex"], "#2563eb")
        self.assertEqual(colors["blanco"]["hex"], "#f8fafc")
        for c in colors.values():
            self.assertTrue(c.get("label"))
            self.assertTrue(c.get("ringHex"))

        elements = {e["id"]: e for e in cat["elements"]}
        expected_ids = {
            "multimedidor-96",
            "voltimetro-72",
            "amperimetro-72",
            "selectora-22",
            "emergencia-22",
            "pulsador-22",
            "piloto-22",
        }
        self.assertEqual(set(elements.keys()), expected_ids)
        for item in elements.values():
            self.assertTrue(item.get("source"))
            self.assertTrue(item.get("status"))
            self.assertTrue(item.get("bomCategory"))
            self.assertIn(item["cutoutType"], ("rect", "circle"))

        m4m = elements["multimedidor-96"]
        self.assertEqual(m4m["cutoutMm"], [92, 92])
        self.assertEqual(m4m["frontMm"], [96, 96])
        self.assertEqual(m4m["depthMm"], 57)
        self.assertEqual(m4m["orderCode"], "2CSG251141R4051")

    def test_pilot_color_spec_known_and_fallback(self):
        verde = puerta.pilot_color_spec("verde")
        self.assertEqual(verde["id"], "verde")
        self.assertEqual(verde["hex"], "#16a34a")

        ambar = puerta.pilot_color_spec("Ámbar")
        self.assertEqual(ambar["id"], "ambar")
        self.assertEqual(ambar["hex"], "#eab308")

        for unknown in ("violeta", "", None, "   "):
            fallback = puerta.pilot_color_spec(unknown)
            self.assertEqual(fallback["id"], "rojo")
            self.assertEqual(fallback["hex"], "#d92d20")


class TestDoorElementsPlacementAndResolve(unittest.TestCase):
    def test_add_door_element_non_overlapping_and_inside_margin(self):
        proj = _sample_project(width=600, height=800)
        ids_to_add = [
            ("multimedidor-96", "M1", None),
            ("voltimetro-72", "V1", None),
            ("amperimetro-72", "A1", None),
            ("selectora-22", "MAN/AUT", None),
            ("emergencia-22", "PE", None),
            ("pulsador-22", "MARCHA", "verde"),
            ("pulsador-22", "PARADA", "rojo"),
            ("piloto-22", "FALLA", "ambar"),
        ]
        created = []
        for cat_id, label, color in ids_to_add:
            created.append(puerta.add_door_element(proj, cat_id, label=label, color=color))

        self.assertEqual(len(proj["doorElements"]), len(ids_to_add))
        self.assertEqual(len({el["id"] for el in created}), len(ids_to_add))

        resolved = puerta.resolve_door_elements(proj)
        self.assertEqual(len(resolved), len(ids_to_add))

        margin = puerta.load_door_catalog()["layout"]["marginMm"]
        for el in resolved:
            self.assertGreaterEqual(el["x"] - el["frontW"] / 2.0, margin - 0.1)
            self.assertLessEqual(el["x"] + el["frontW"] / 2.0, 600 - margin + 0.1)
            self.assertGreaterEqual(el["y"] - el["frontH"] / 2.0, margin - 0.1)
            self.assertLessEqual(el["y"] + el["frontH"] / 2.0, 800 - margin + 0.1)

        # Ningún par de elementos puede solaparse
        for i, a in enumerate(resolved):
            for b in resolved[i + 1 :]:
                overlap_x = abs(a["x"] - b["x"]) < (a["frontW"] + b["frontW"]) / 2.0
                overlap_y = abs(a["y"] - b["y"]) < (a["frontH"] + b["frontH"]) / 2.0
                self.assertFalse(
                    overlap_x and overlap_y,
                    f"Solapamiento entre {a['id']} y {b['id']}",
                )

    def test_add_door_element_clamps_explicit_coordinates(self):
        proj = _sample_project(width=500, height=700)
        # multimedidor-96 tiene front 96x96 -> half = 48, margin = 30 -> [78, 422] x [78, 622]
        e1 = puerta.add_door_element(proj, "multimedidor-96", label="M1", x=-50, y=9999)
        self.assertAlmostEqual(e1["x"], 78.0, places=1)
        self.assertAlmostEqual(e1["y"], 622.0, places=1)

        e2 = puerta.add_door_element(proj, "pulsador-22", label="RESET", x=500, y=0)
        # pulsador-22 tiene frontDiameter 30 -> half = 15, margin = 30 -> [45, 455] x [45, 655]
        self.assertAlmostEqual(e2["x"], 455.0, places=1)
        self.assertAlmostEqual(e2["y"], 45.0, places=1)

    def test_add_door_element_unknown_catalog_id_raises(self):
        proj = _sample_project()
        with self.assertRaises(ValueError):
            puerta.add_door_element(proj, "elemento-inexistente")

    def test_resolve_door_elements_enriches_rect_and_circle(self):
        proj = _sample_project(width=600, height=800)
        proj["doorElements"] = [
            {"id": "m1", "catalogId": "multimedidor-96", "text": "ANALIZADOR", "x": 200, "y": 450},
            {"id": "p1", "catalogId": "emergencia-22", "label": "PARADA EMERG", "x": 10, "y": 10},
            {"id": "bad", "catalogId": "no-existe", "x": 100, "y": 100},
        ]
        resolved = puerta.resolve_door_elements(proj)
        self.assertEqual(len(resolved), 2)

        m1 = resolved[0]
        self.assertEqual(m1["id"], "m1")
        self.assertEqual(m1["catalogId"], "multimedidor-96")
        self.assertEqual(m1["text"], "ANALIZADOR")
        self.assertEqual(m1["cutoutType"], "rect")
        self.assertEqual(m1["cutoutW"], 92.0)
        self.assertEqual(m1["cutoutH"], 92.0)
        self.assertIsNone(m1["cutoutD"])
        self.assertEqual(m1["frontW"], 96.0)
        self.assertEqual(m1["frontH"], 96.0)
        self.assertIsNone(m1["frontD"])
        self.assertIsNone(m1["color"])
        self.assertIsNone(m1["colorHex"])
        self.assertEqual(m1["bomCategory"], "Instrumentación")
        self.assertEqual(m1["orderCode"], "2CSG251141R4051")
        self.assertTrue(m1["status"].startswith("a confirmar"))
        self.assertIn("M4M", m1["source"])

        p1 = resolved[1]
        self.assertEqual(p1["id"], "p1")
        self.assertEqual(p1["text"], "PARADA EMERG")
        self.assertEqual(p1["cutoutType"], "circle")
        self.assertEqual(p1["cutoutD"], 22.5)
        self.assertEqual(p1["frontD"], 40.0)
        # clamped: margin 30 + half 20 = 50
        self.assertEqual(p1["x"], 50.0)
        self.assertEqual(p1["y"], 50.0)
        self.assertEqual(p1["color"], "rojo")
        self.assertEqual(p1["colorHex"], "#d92d20")
        self.assertEqual(p1["bomCategory"], "Comando")

    def test_resolve_handles_missing_enclosure_and_tiny_door(self):
        proj_no_enc = {"doorElements": [{"catalogId": "voltimetro-72", "x": 300, "y": 400}]}
        res = puerta.resolve_door_elements(proj_no_enc)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["x"], 300.0)

        proj_tiny = _sample_project(width=100, height=100)
        proj_tiny["doorElements"] = [{"catalogId": "multimedidor-96", "x": 0, "y": 0}]
        res_tiny = puerta.resolve_door_elements(proj_tiny)
        self.assertEqual(res_tiny[0]["x"], 50.0)
        self.assertEqual(res_tiny[0]["y"], 50.0)


class TestDoorBomItems(unittest.TestCase):
    def test_door_bom_items_empty(self):
        self.assertEqual(puerta.door_bom_items(_sample_project()), [])

    def test_door_bom_items_grouping_and_modes(self):
        proj = _sample_project()
        puerta.add_door_element(proj, "multimedidor-96", label="M1")
        puerta.add_door_element(proj, "pulsador-22", label="MARCHA 1", color="verde")
        puerta.add_door_element(proj, "pulsador-22", label="MARCHA 2", color="verde")
        puerta.add_door_element(proj, "pulsador-22", label="PARADA", color="rojo")
        puerta.add_door_element(proj, "piloto-22", label="", color="azul")

        rows = puerta.door_bom_items(proj)
        self.assertEqual(len(rows), 4)

        by_desc = {r["description"]: r for r in rows}
        m4m_row = next(r for r in rows if r["category"] == "Instrumentación")
        self.assertEqual(m4m_row["code"], "2CSG251141R4051")
        self.assertEqual(m4m_row["quantity"], 1)
        self.assertEqual(m4m_row["unit"], "u")
        self.assertEqual(m4m_row["tags"], "M1")
        self.assertIn("a confirmar", m4m_row["status"])
        self.assertTrue(m4m_row["source"])

        green_row = next(r for r in rows if "color verde" in r["description"])
        self.assertEqual(green_row["category"], "Comando")
        self.assertEqual(green_row["quantity"], 2)
        self.assertEqual(green_row["tags"], "MARCHA 1, MARCHA 2")
        self.assertEqual(green_row["code"], "")
        self.assertEqual(green_row["status"], "genérico")

        red_row = next(r for r in rows if "color rojo" in r["description"])
        self.assertEqual(red_row["quantity"], 1)
        self.assertEqual(red_row["tags"], "PARADA")

        blue_pilot = next(r for r in rows if r["category"] == "Señalización")
        self.assertEqual(blue_pilot["quantity"], 1)
        self.assertTrue(blue_pilot["tags"].startswith("de-"))
        self.assertIn("color azul", blue_pilot["description"])
        self.assertEqual(len(by_desc), 4)

        generic_rows = puerta.door_bom_items(proj, generic=True)
        m4m_gen = next(r for r in generic_rows if r["category"] == "Instrumentación")
        self.assertEqual(m4m_gen["code"], "")
        self.assertEqual(m4m_gen["source"], "")


if __name__ == "__main__":
    unittest.main()
