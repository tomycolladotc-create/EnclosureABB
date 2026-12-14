"""Pruebas unitarias para obras.py (P3.9 árbol de obras y P3.10 diff de revisiones)."""
import copy
import json
import unittest
from pathlib import Path

from obras import (
    DEFAULT_OBRA,
    MAX_REVISION_SNAPSHOTS,
    append_revision_snapshot,
    build_obra_tree,
    diff_projects,
    make_revision_snapshot,
)

ROOT = Path(__file__).resolve().parents[1]
CAT = json.loads((ROOT / "datos" / "catalogo_abb.json").read_text(encoding="utf-8"))


def _dev(tag, model, *, circuit=None, poles=4, cable=None, description=None, order_code=None, in_a=None):
    marking = {"In": str(in_a)} if in_a is not None else {}
    d = {
        "tag": tag,
        "model": model,
        "poles": poles,
        "marking": marking,
    }
    if circuit is not None:
        d["circuit"] = circuit
    if cable is not None:
        d["cable"] = cable
    if description is not None:
        d["description"] = description
    if order_code is not None:
        d["orderCode"] = order_code
    return d


def _board(name, devices, *, obra="", enclosure_id="sr2-srn4315k", feeder=None):
    p = {
        "project": name,
        "obra": obra,
        "enclosure": {"id": enclosure_id},
        "devices": devices,
        "devicesNotDrawn": [],
        "accessories": [],
    }
    if feeder is not None:
        p["feeder"] = feeder
    return p


class TestBuildObraTree(unittest.TestCase):
    def test_agrupa_por_obra_y_resuelve_arbol_padre_hijo(self):
        projects = {
            "p_tgp": _board(
                "TGP",
                [
                    _dev("QF0", "XT2N 160 TMA 160-1600 4P", in_a=160),
                    _dev("QF1", "S204 C63", circuit="TS1", poles=4, in_a=63),
                    _dev("QF2", "S204 C40", circuit="TS2", poles=4, in_a=40),
                ],
                obra="Planta Norte",
                enclosure_id="sr2-srn4420k",
            ),
            "p_ts1": _board(
                "TS1",
                [
                    _dev("QF0", "S204 C63", poles=4, in_a=63),
                    _dev("QF11", "S202 C16", circuit="Iluminación", poles=2, in_a=16),
                ],
                obra="Planta Norte",
                feeder={"from": "  tgp  ", "upstreamTag": "QF1"},
            ),
            "p_ts2": _board(
                "TS2",
                [
                    _dev("QF0", "S204 C32", poles=4, in_a=32),
                ],
                obra="Planta Norte",
                # Sin feeder.from: debe vincularse por upstreamTag == QF2
                feeder={"upstreamTag": "QF2"},
            ),
            "p_suelto": _board(
                "Tablero Auxiliar",
                [_dev("QF0", "S202 C25", poles=2, in_a=25)],
                obra="   ",
            ),
        }

        tree = build_obra_tree(projects, CAT)

        obra_names = [o["name"] for o in tree["obras"]]
        self.assertEqual(obra_names, ["Planta Norte", DEFAULT_OBRA])

        planta = tree["obras"][0]
        self.assertEqual(planta["boardsCount"], 3)
        self.assertEqual(planta["roots"], ["p_tgp"])
        self.assertEqual(planta["warningsCount"], 0)

        self.assertEqual(tree["roots"], ["p_tgp", "p_suelto"])
        self.assertEqual(tree["coherenceWarnings"], [])

        by_id = {n["id"]: n for n in tree["nodes"]}
        self.assertIsNone(by_id["p_tgp"]["parentId"])
        self.assertEqual(by_id["p_tgp"]["children"], ["p_ts1", "p_ts2"])
        self.assertEqual(by_id["p_tgp"]["mainInA"], 160.0)
        self.assertEqual(by_id["p_tgp"]["enclosureId"], "sr2-srn4420k")
        self.assertEqual(by_id["p_tgp"]["devicesCount"], 3)

        self.assertEqual(by_id["p_ts1"]["parentId"], "p_tgp")
        self.assertEqual(by_id["p_ts1"]["feederFrom"], "tgp")
        self.assertEqual(by_id["p_ts1"]["upstreamTag"], "QF1")

        self.assertEqual(by_id["p_ts2"]["parentId"], "p_tgp")
        self.assertEqual(by_id["p_ts2"]["mainInA"], 32.0)

        self.assertEqual(by_id["p_suelto"]["obra"], DEFAULT_OBRA)

    def test_alerta_coherencia_calibre_aguas_arriba_y_abajo(self):
        projects = {
            "padre": _board(
                "TGP",
                [
                    _dev("QF0", "XT2N 160 TMA 160-1600 4P", in_a=160),
                    _dev("QF10", "S204 C32", circuit="TS-Bombas", poles=4, in_a=32),
                ],
                obra="Obra Sur",
            ),
            "hijo": _board(
                "TS-Bombas",
                [
                    _dev("QF0", "S204 C63", poles=4, in_a=63),
                    _dev("QF1", "S204 C20", circuit="Bomba 1", poles=4, in_a=20),
                ],
                obra="Obra Sur",
                feeder={"from": "TGP", "upstreamTag": "QF10"},
            ),
        }

        tree = build_obra_tree(projects, CAT)
        self.assertEqual(len(tree["coherenceWarnings"]), 1)
        warn = tree["coherenceWarnings"][0]
        self.assertEqual(warn["parentId"], "padre")
        self.assertEqual(warn["childId"], "hijo")
        self.assertIn("TS-Bombas", warn["message"])
        self.assertIn("63", warn["message"])
        self.assertIn("32", warn["message"])
        self.assertEqual(tree["obras"][0]["warningsCount"], 1)


class TestDiffProjects(unittest.TestCase):
    def _sample_project(self):
        return _board(
            "TS-1",
            [
                _dev("QF0", "S204 C40", poles=4, in_a=40),
                _dev("QF1", "S202 C16", circuit="C1", poles=2, cable="2x2.5", description="Iluminación", in_a=16),
                _dev("QF2", "S202 C20", circuit="C2", poles=2, cable="2x4", description="Tomas", in_a=20),
            ],
            obra="Obra Demo",
            enclosure_id="sr2-srn4315k",
        )

    def test_proyectos_identicos_sin_cambios(self):
        p1 = self._sample_project()
        p2 = copy.deepcopy(p1)
        diff = diff_projects(p1, p2, CAT)
        self.assertFalse(diff["hasChanges"])
        self.assertFalse(diff["enclosureChanged"])
        self.assertEqual(diff["added"], [])
        self.assertEqual(diff["removed"], [])
        self.assertEqual(diff["modified"], [])
        self.assertEqual(diff["bomAdded"], [])
        self.assertEqual(diff["bomRemoved"], [])
        self.assertEqual(diff["bomChanged"], [])
        self.assertEqual(diff["summary"], "Sin cambios respecto a la versión anterior")

    def test_cambio_de_gabinete_equipos_y_cantidad_bom(self):
        old_p = self._sample_project()
        new_p = copy.deepcopy(old_p)
        # 1) Cambio de envolvente
        new_p["enclosure"]["id"] = "sr2-srn4420k"
        # 2) Modificar C1 (modelo y cable)
        new_p["devices"][1]["model"] = "S202 C20"
        new_p["devices"][1]["marking"]["In"] = "20"
        new_p["devices"][1]["cable"] = "2x4"
        # 3) Quitar C2 (tag QF2) y agregar C3 (mismo modelo S202 C20 -> cambia cantidad BOM)
        new_p["devices"].pop(2)
        new_p["devices"].append(_dev("QF3", "S202 C20", circuit="C3", poles=2, in_a=20))
        new_p["devices"].append(_dev("QF4", "S202 C20", circuit="C4", poles=2, in_a=20))

        diff = diff_projects(old_p, new_p, CAT)
        self.assertTrue(diff["hasChanges"])
        self.assertTrue(diff["enclosureChanged"])
        self.assertEqual(diff["oldEnclosure"], "sr2-srn4315k")
        self.assertEqual(diff["newEnclosure"], "sr2-srn4420k")

        self.assertEqual([d["key"] for d in diff["added"]], ["C3", "C4"])
        self.assertEqual([d["key"] for d in diff["removed"]], ["C2"])
        self.assertEqual(len(diff["modified"]), 1)
        self.assertEqual(diff["modified"][0]["key"], "C1")
        self.assertTrue(any("Modelo" in c for c in diff["modified"][0]["changes"]))
        self.assertTrue(any("Cable" in c for c in diff["modified"][0]["changes"]))

        # S202 C20 pasó de 1 u (solo C2) a 3 u (C1, C3, C4) -> delta +2 en BOM
        c20_changes = [b for b in diff["bomChanged"] if "S202" in b["description"] and "C20" in b["description"]]
        self.assertEqual(len(c20_changes), 1)
        self.assertEqual(c20_changes[0]["oldQty"], 1)
        self.assertEqual(c20_changes[0]["newQty"], 3)
        self.assertEqual(c20_changes[0]["delta"], 2)

        self.assertIn("sr2-srn4315k → sr2-srn4420k", diff["summary"])
        self.assertIn("+2 equipo(s)", diff["summary"])
        self.assertIn("-1 equipo(s)", diff["summary"])
        self.assertIn("1 equipo(s) modificado(s)", diff["summary"])
        self.assertIn("cambio(s) en BOM", diff["summary"])

    def test_snapshot_compacto_y_limite_de_cinco(self):
        proj = self._sample_project()
        proj["extraPesado"] = {"bloques": [1, 2, 3]}

        snap = make_revision_snapshot(proj)
        self.assertEqual(snap["enclosure"]["id"], "sr2-srn4315k")
        self.assertNotIn("extraPesado", snap)
        for key in ("enclosure", "devices", "devicesNotDrawn", "signals", "thermal", "doorElements", "terminalBlock", "accessories"):
            self.assertIn(key, snap)

        # El snapshot sirve directamente para diff_projects sin falsos cambios.
        self.assertFalse(diff_projects(snap, proj, CAT)["hasChanges"])

        # Guardar 7 revisiones debe conservar únicamente las últimas 5.
        for i in range(1, 8):
            append_revision_snapshot(proj, revision=f"R{i}", date=f"2026-12-0{i}")

        self.assertEqual(len(proj["revisionSnapshots"]), MAX_REVISION_SNAPSHOTS)
        self.assertEqual([s["revision"] for s in proj["revisionSnapshots"]], ["R3", "R4", "R5", "R6", "R7"])


if __name__ == "__main__":
    unittest.main()
