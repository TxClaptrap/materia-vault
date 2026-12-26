# SPDX-License-Identifier: MIT
"""Pruebas de importacion con destino explicito (coleccion vs listas)."""

from __future__ import annotations

import unittest
from pathlib import Path

from tests.helpers import DbTestCase

from app import artcards, collection_ops, lists, transfer
from app.server import Api

CID = "11111111-1111-4111-8111-111111111111"
CID_JA = "11111111-1111-4111-8111-111111111112"
CID_FIC = "11111111-1111-4111-8111-111111111113"

LIST_CSV = f"""list_name,scryfall_id,finish,language,quantity,notes
Vender,{CID},nonfoil,en,2,repetida
Otra,{CID_JA},nonfoil,ja,1,
"""


def variant_id(conn, sid, finish, language="en"):
    row = conn.execute(
        "SELECT id FROM variants WHERE scryfall_id=? AND finish=? AND language=?",
        (sid, finish, language),
    ).fetchone()
    return int(row["id"]) if row else None


def collection_snapshot(conn):
    row = conn.execute(
        "SELECT COUNT(*) AS items, COALESCE(SUM(quantity),0) AS units FROM collection_items"
    ).fetchone()
    return row["items"], row["units"]


class ImportTargetsTestCase(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()


class TestListImport(ImportTargetsTestCase):
    def test_importar_a_lista_nueva_no_cambia_la_coleccion(self):
        before = collection_snapshot(self.conn)
        stats = transfer.import_list_items_csv(
            self.conn, LIST_CSV, override_list="Nueva", mode="merge"
        )
        self.assertEqual(stats["imported"], 2)
        self.assertEqual(stats["target_list"], "Nueva")
        self.assertEqual(collection_snapshot(self.conn), before)

        created = lists.list_lists(self.conn)
        self.assertEqual([l["name"] for l in created], ["Nueva"])
        self.assertEqual(len(lists.list_items(self.conn, created[0]["id"])), 2)

    def test_override_ignora_el_list_name_original(self):
        transfer.import_list_items_csv(self.conn, LIST_CSV, override_list="Solo esta", mode="merge")
        names = [l["name"] for l in lists.list_lists(self.conn)]
        self.assertEqual(names, ["Solo esta"])
        self.assertNotIn("Vender", names)
        self.assertNotIn("Otra", names)

    def test_lista_existente_recibe_todo(self):
        target = lists.create_list(self.conn, "Existente")
        stats = transfer.import_list_items_csv(
            self.conn, LIST_CSV, override_list="Existente", mode="merge"
        )
        self.assertEqual(stats["imported"], 2)
        self.assertEqual(len(lists.list_items(self.conn, target["id"])), 2)
        self.assertEqual(len(lists.list_lists(self.conn)), 1)

    def test_replace_solo_vacia_la_lista_objetivo(self):
        a = lists.create_list(self.conn, "A")
        b = lists.create_list(self.conn, "B")
        vid_a = variant_id(self.conn, CID, "nonfoil")
        vid_b = variant_id(self.conn, CID_FIC, "nonfoil")
        lists.add_item(self.conn, a["id"], vid_a, quantity=5)
        lists.add_item(self.conn, b["id"], vid_b, quantity=3)
        before_units = collection_snapshot(self.conn)

        stats = transfer.import_list_items_csv(
            self.conn, LIST_CSV, override_list="A", mode="replace"
        )
        self.assertEqual(stats["imported"], 2)
        # A se ha sustituido por el CSV (2 elementos), B sigue intacta.
        self.assertEqual(len(lists.list_items(self.conn, a["id"])), 2)
        b_items = lists.list_items(self.conn, b["id"])
        self.assertEqual(len(b_items), 1)
        self.assertEqual(b_items[0]["quantity"], 3)
        # La coleccion no se toca.
        self.assertEqual(collection_snapshot(self.conn), before_units)

    def test_merge_dos_veces_no_duplica(self):
        transfer.import_list_items_csv(self.conn, LIST_CSV, override_list="Nueva", mode="merge")
        second = transfer.import_list_items_csv(
            self.conn, LIST_CSV, override_list="Nueva", mode="merge"
        )
        self.assertEqual(second["imported"], 0)
        self.assertEqual(second["duplicates"], 2)
        target = lists.list_lists(self.conn)[0]
        self.assertEqual(len(lists.list_items(self.conn, target["id"])), 2)

    def test_sin_override_mantiene_compatibilidad(self):
        stats = transfer.import_list_items_csv(self.conn, LIST_CSV, mode="merge")
        self.assertEqual(stats["imported"], 2)
        names = sorted(l["name"] for l in lists.list_lists(self.conn))
        self.assertEqual(names, ["Otra", "Vender"])

    def test_csv_sin_list_name_ni_override_falla_por_fila(self):
        csv_text = f"""scryfall_id,finish,language,quantity
{CID},nonfoil,en,1
"""
        stats = transfer.import_list_items_csv(self.conn, csv_text, mode="merge")
        self.assertEqual(stats["imported"], 0)
        self.assertEqual(stats["skipped"], 1)


class TestListImportApi(ImportTargetsTestCase):
    def setUp(self):
        super().setUp()
        self.api = Api(db_path=Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]))

    def call(self, method, path, body=None):
        return self.api.handle(method, path, {}, body or {})

    def test_api_import_list_con_override(self):
        before = collection_snapshot(self.conn)
        status, stats, _ = self.call(
            "POST", "/api/import/list",
            body={"csv": LIST_CSV, "mode": "merge", "override_list": "Nueva"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(stats["imported"], 2)
        self.assertEqual(stats["destination"], "lista:Nueva")
        self.assertIsNotNone(stats["backup"])
        self.assertEqual(collection_snapshot(self.conn), before)

    def test_api_import_collection_sigue_funcionando(self):
        csv_text = transfer.export_collection_csv(self.conn)
        self.conn.execute("DELETE FROM collection_items")
        status, stats, _ = self.call(
            "POST", "/api/import/collection", body={"csv": csv_text, "mode": "merge"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(stats["destination"], "coleccion")
        self.assertEqual(stats["imported"], 7)

    def test_api_import_list_sin_csv_falla(self):
        status, _, _ = self.call("POST", "/api/import/list", body={"mode": "merge"})
        self.assertEqual(status, 400)


class TestZipSigueFuncionando(ImportTargetsTestCase):
    def test_zip_roundtrip(self):
        target = lists.create_list(self.conn, "Vender")
        lists.add_item(self.conn, target["id"], variant_id(self.conn, CID, "nonfoil"), 1)
        data = transfer.export_zip(self.conn)
        self.conn.execute("DELETE FROM collection_items")
        self.conn.execute("DELETE FROM custom_lists")
        result = transfer.import_zip(self.conn, data, mode="merge")
        self.assertEqual(result["collection"]["imported"], 7)
        self.assertEqual(result["list_items"]["imported"], 1)


class TestImportUiEstatica(unittest.TestCase):
    def setUp(self):
        from tests.helpers import ROOT

        self.html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")

    def test_coleccion_tiene_exportar_e_importar(self):
        self.assertIn('id="collection-import-btn"', self.html)
        self.assertIn("/api/export/collection.csv", self.html)

    def test_listas_tienen_importar(self):
        self.assertIn('id="list-import-btn"', self.html)
        self.assertIn('id="list-import-detail-btn"', self.html)
        self.assertIn('id="list-export"', self.html)

    def test_faltantes_solo_exporta(self):
        self.assertIn('id="missing-export"', self.html)
        self.assertNotIn("missing-import", self.html)
        self.assertNotIn("/api/import/collection", self.html)

    def test_ignoradas_solo_exporta(self):
        self.assertIn("/api/export/ignored.csv", self.html)
        self.assertNotIn("ignored-import", self.html)

    def test_artes_exporta_e_importa(self):
        self.assertIn("/api/artcards/export.csv", self.html)
        self.assertIn('id="artcards-import-btn"', self.html)

    def test_avanzado_solo_zip(self):
        self.assertIn('id="zip-file"', self.html)
        self.assertIn('id="zip-import-btn"', self.html)
        self.assertNotIn('id="import-target"', self.html)
        self.assertNotIn("Selecciona destino", self.html)

    def test_modal_de_importacion(self):
        self.assertIn('id="import-modal"', self.html)
        self.assertIn('id="import-modal-file"', self.js)
        self.assertIn('id="import-modal-mode"', self.js)
        self.assertIn('id="import-modal-run"', self.html)

    def test_destino_decide_el_endpoint(self):
        self.assertIn('endpoint = "/api/import/collection"', self.js)
        self.assertIn('endpoint = "/api/import/list"', self.js)
        self.assertIn('endpoint = "/api/import/artcards"', self.js)
        self.assertIn("override_list: target", self.js)

    def test_confirmacion_para_replace(self):
        self.assertIn("¿Reemplazar el contenido del destino", self.js)
        self.assertIn("¿Reemplazar colección, listas, ignoradas y artes", self.js)

    def test_boton_deshabilitado_mientras_procesa(self):
        self.assertIn("button.disabled = true;", self.js)
        self.assertIn("button.disabled = false;", self.js)


class TestImportArtcards(ImportTargetsTestCase):
    ART_CSV = """set_code,collector_number,name,variant,language,quantity,owned,signed_gold,notes
afin,1,Astro,normal,en,1,1,0,nota
afin,1,Astro,gold_stamped,en,1,0,1,
afic,2,Amarant,normal,en,2,0,0,
"""

    def setUp(self):
        super().setUp()
        self.conn.execute("DELETE FROM artcard_review")

    def test_merge_dos_veces_no_duplica(self):
        before = collection_snapshot(self.conn)
        first = transfer.import_artcards_csv(self.conn, self.ART_CSV, mode="merge")
        self.assertEqual(first["imported"], 3)
        second = transfer.import_artcards_csv(self.conn, self.ART_CSV, mode="merge")
        self.assertEqual(second["imported"], 0)
        self.assertEqual(second["duplicates"], 3)
        self.assertEqual(len(artcards.list_artcards(self.conn)), 3)
        self.assertEqual(collection_snapshot(self.conn), before)

    def test_replace_exacto_sin_tocar_coleccion(self):
        artcards.create_artcard(
            self.conn, name="Extra", set_code="afin", collector_number="99",
            variant="normal", language="en",
        )
        before = collection_snapshot(self.conn)
        stats = transfer.import_artcards_csv(self.conn, self.ART_CSV, mode="replace")
        self.assertEqual(stats["imported"], 3)
        rows = artcards.list_artcards(self.conn)
        self.assertEqual(len(rows), 3)
        self.assertNotIn("Extra", [r["name"] for r in rows])
        self.assertEqual(collection_snapshot(self.conn), before)

    def test_preserva_owned_variante_y_cantidad(self):
        transfer.import_artcards_csv(self.conn, self.ART_CSV, mode="merge")
        rows = {
            (r["set_code"], r["collector_number"], r["variant"]): r
            for r in artcards.list_artcards(self.conn)
        }
        self.assertEqual(rows[("afin", "1", "normal")]["owned"], 1)
        self.assertEqual(rows[("afin", "1", "gold_stamped")]["signed_gold"], 1)
        self.assertEqual(rows[("afic", "2", "normal")]["quantity"], 2)

    def test_formato_antiguo_confirmed_a_owned(self):
        csv_old = """set_code,collector_number,name,variant,language,status
afin,5,Vieja,normal,en,confirmed
"""
        transfer.import_artcards_csv(self.conn, csv_old, mode="merge")
        row = [r for r in artcards.list_artcards(self.conn) if r["collector_number"] == "5"][0]
        self.assertEqual(row["owned"], 1)

    def test_fila_invalida_no_rompe_el_resto(self):
        csv_bad = """set_code,collector_number,name,variant,language
,1,Sin set,normal,en
afin,7,Buena,normal,en
"""
        stats = transfer.import_artcards_csv(self.conn, csv_bad, mode="merge")
        self.assertEqual(stats["imported"], 1)
        self.assertEqual(stats["skipped"], 1)

    def test_api_import_artcards(self):
        api = Api(db_path=Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]))
        before = collection_snapshot(self.conn)
        status, stats, _ = api.handle(
            "POST", "/api/import/artcards", {}, {"csv": self.ART_CSV, "mode": "merge"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(stats["imported"], 3)
        self.assertEqual(stats["destination"], "artcards")
        self.assertIsNotNone(stats["backup"])
        self.assertEqual(collection_snapshot(self.conn), before)


if __name__ == "__main__":
    unittest.main()
