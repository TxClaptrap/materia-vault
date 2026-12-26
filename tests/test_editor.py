# SPDX-License-Identifier: MIT
"""Pruebas del editor de coleccion, faltantes ignorados, listas y transferencia."""

from __future__ import annotations

import base64
import unittest
from pathlib import Path

from tests.helpers import DbTestCase

from app import collection, collection_ops, groups, lists, transfer
from app.server import Api

CID = "11111111-1111-4111-8111-111111111111"
CID_FIC = "11111111-1111-4111-8111-111111111113"
TERRA = "22222222-2222-4222-8222-222222222221"
ULTIMA = "77777777-7777-4777-8777-777777777771"


def variant_id(conn, sid, finish, language="en"):
    row = conn.execute(
        "SELECT id FROM variants WHERE scryfall_id=? AND finish=? AND language=?",
        (sid, finish, language),
    ).fetchone()
    return int(row["id"]) if row else None


def owned(conn, vid):
    return conn.execute(
        "SELECT COALESCE(SUM(quantity),0) AS q FROM collection_items WHERE variant_id=?",
        (vid,),
    ).fetchone()["q"]


def ignore_variant(conn, vid, reason=None):
    return groups.ignore_group(
        conn, groups.group_key(conn, vid), groups.variant_finish(conn, vid), reason
    )


def ignored_total(conn):
    return groups.list_ignored_groups(conn)["total"]


def missing_keys(conn):
    data = collection.missing_page(conn, per_page=1000)
    return {(i["scryfall_id"], i["finish"], i["language"]) for i in data["items"]}


class EditorTestCase(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()


class TestCollectionComplement(EditorTestCase):
    def test_normal_y_foil_se_complementan(self):
        foil = variant_id(self.conn, CID, "foil")
        nonfoil = variant_id(self.conn, CID, "nonfoil")
        self.assertNotIn((CID, "foil", "en"), missing_keys(self.conn))

        # Quitar el foil: vuelve a faltantes, el nonfoil sigue fuera.
        collection_ops.remove_variant(self.conn, foil)
        keys = missing_keys(self.conn)
        self.assertIn((CID, "foil", "en"), keys)
        self.assertNotIn((CID, "nonfoil", "en"), keys)
        self.assertEqual(owned(self.conn, nonfoil), 1)

        # Volver a añadirlo: desaparece de faltantes.
        collection_ops.add_to_collection(self.conn, foil, quantity=1)
        self.assertNotIn((CID, "foil", "en"), missing_keys(self.conn))

    def test_borrar_ultima_copia_devuelve_a_faltantes(self):
        vid = variant_id(self.conn, CID, "foil")
        for item in collection_ops.collection_items_for_variant(self.conn, vid):
            collection_ops.delete_item(self.conn, item["id"])
        self.assertEqual(owned(self.conn, vid), 0)
        self.assertIn((CID, "foil", "en"), missing_keys(self.conn))

    def test_otra_impresion_del_mismo_nombre_sigue_faltando(self):
        # Tengo FIN 216 nonfoil; FIC 100 no.
        self.assertIn((CID_FIC, "nonfoil", "en"), missing_keys(self.conn))

    def test_add_suma_cantidad(self):
        vid = variant_id(self.conn, CID, "nonfoil")
        before = owned(self.conn, vid)
        collection_ops.add_to_collection(self.conn, vid, quantity=2)
        self.assertEqual(owned(self.conn, vid), before + 2)

    def test_add_condicion_distinta_crea_fila(self):
        vid = variant_id(self.conn, CID, "nonfoil")
        before = self.conn.execute(
            "SELECT COUNT(*) AS n FROM collection_items WHERE variant_id=?", (vid,)
        ).fetchone()["n"]
        collection_ops.add_to_collection(self.conn, vid, quantity=1, condition="played")
        after = self.conn.execute(
            "SELECT COUNT(*) AS n FROM collection_items WHERE variant_id=?", (vid,)
        ).fetchone()["n"]
        self.assertEqual(after, before + 1)

    def test_update_y_delete_item(self):
        vid = variant_id(self.conn, CID, "nonfoil")
        item = collection_ops.collection_items_for_variant(self.conn, vid)[0]
        updated = collection_ops.update_item(self.conn, item["id"], quantity=5, condition="excellent")
        self.assertEqual(updated["owned"], 5)
        deleted = collection_ops.delete_item(self.conn, item["id"])
        self.assertEqual(deleted["owned"], 0)

    def test_estado_de_variante(self):
        vid = variant_id(self.conn, CID, "foil")
        state = collection_ops.variant_state(self.conn, vid)
        self.assertTrue(state["in_collection"])
        self.assertFalse(state["ignored"])


class TestIgnoredMissing(EditorTestCase):
    def _missing(self):
        data = groups.missing_groups(self.conn, per_page=1000)
        return {i["group_key"] for i in data["items"]}

    def _missing_finishes(self, gk):
        data = groups.missing_groups(self.conn, per_page=1000)
        for item in data["items"]:
            if item["group_key"] == gk:
                return {f["finish"] for f in item["finishes"] if f["missing"]}
        return set()

    def test_ignorar_y_restaurar(self):
        vid = variant_id(self.conn, CID, "foil")
        gk = groups.group_key(self.conn, vid)
        collection_ops.remove_variant(self.conn, vid)
        self.assertIn("foil", self._missing_finishes(gk))

        groups.ignore_group(self.conn, gk, "foil", "no la quiero")
        self.assertNotIn("foil", self._missing_finishes(gk))
        self.assertEqual(groups.list_ignored_groups(self.conn)["total"], 1)

        groups.restore_group(self.conn, gk, "foil")
        self.assertIn("foil", self._missing_finishes(gk))
        self.assertEqual(groups.list_ignored_groups(self.conn)["total"], 0)

    def test_ignorar_no_borra_del_catalogo(self):
        vid = variant_id(self.conn, CID, "foil")
        gk = groups.group_key(self.conn, vid)
        groups.ignore_group(self.conn, gk, "foil")
        self.assertIsNotNone(
            self.conn.execute("SELECT 1 FROM printings WHERE scryfall_id=?", (CID,)).fetchone()
        )
        self.assertIsNotNone(
            self.conn.execute("SELECT 1 FROM variants WHERE id=?", (vid,)).fetchone()
        )

    def test_anadir_una_ignorada_la_quita_de_ignoradas(self):
        vid = variant_id(self.conn, CID, "foil")
        gk = groups.group_key(self.conn, vid)
        collection_ops.remove_variant(self.conn, vid)
        groups.ignore_group(self.conn, gk, "foil")
        collection_ops.add_to_collection(self.conn, vid, quantity=1)
        self.assertEqual(groups.list_ignored_groups(self.conn)["total"], 0)

    def test_ignorada_no_cuenta_en_el_total_de_faltantes(self):
        vid = variant_id(self.conn, CID, "foil")
        gk = groups.group_key(self.conn, vid)
        collection_ops.remove_variant(self.conn, vid)
        before = groups.count_missing_groups(self.conn)
        groups.ignore_group(self.conn, gk, "foil")
        self.assertEqual(groups.count_missing_groups(self.conn), before - 1)


class TestLists(EditorTestCase):
    def test_crud_de_listas(self):
        created = lists.create_list(self.conn, "Vender", "cartas duplicadas")
        self.assertEqual(created["name"], "Vender")
        self.assertEqual(created["items"], 0)

        renamed = lists.rename_list(self.conn, created["id"], "Vender ya")
        self.assertEqual(renamed["name"], "Vender ya")

        self.assertEqual(len(lists.list_lists(self.conn)), 1)
        self.assertTrue(lists.delete_list(self.conn, created["id"]))
        self.assertIsNone(lists.get_list(self.conn, created["id"]))

    def test_nombre_duplicado_falla(self):
        lists.create_list(self.conn, "Vender")
        with self.assertRaises(ValueError):
            lists.create_list(self.conn, "vender")

    def test_nombre_vacio_falla(self):
        with self.assertRaises(ValueError):
            lists.create_list(self.conn, "   ")

    def test_anadir_y_editar_items(self):
        target = lists.create_list(self.conn, "Repetidas")
        vid = variant_id(self.conn, CID, "nonfoil")
        item = lists.add_item(self.conn, target["id"], vid, quantity=2, notes="para cambiar")
        self.assertEqual(item["quantity"], 2)
        updated = lists.update_item(self.conn, item["id"], quantity=3, notes="cambiado")
        self.assertEqual(updated["quantity"], 3)
        self.assertTrue(lists.delete_item(self.conn, item["id"]))
        self.assertEqual(lists.list_items(self.conn, target["id"]), [])

    def test_mover_entre_listas_no_cambia_owned(self):
        a = lists.create_list(self.conn, "A")
        b = lists.create_list(self.conn, "B")
        vid = variant_id(self.conn, CID, "nonfoil")
        owned_before = owned(self.conn, vid)
        item = lists.add_item(self.conn, a["id"], vid, quantity=1)

        lists.move_item(self.conn, item["id"], b["id"])
        self.assertEqual(owned(self.conn, vid), owned_before)
        self.assertEqual(lists.list_items(self.conn, a["id"]), [])
        self.assertEqual(len(lists.list_items(self.conn, b["id"])), 1)

    def test_mover_parcial(self):
        a = lists.create_list(self.conn, "A")
        b = lists.create_list(self.conn, "B")
        vid = variant_id(self.conn, CID, "nonfoil")
        item = lists.add_item(self.conn, a["id"], vid, quantity=3)
        lists.move_item(self.conn, item["id"], b["id"], quantity=1)
        self.assertEqual(lists.list_items(self.conn, a["id"])[0]["quantity"], 2)
        self.assertEqual(lists.list_items(self.conn, b["id"])[0]["quantity"], 1)

    def test_borrar_lista_no_borra_coleccion(self):
        target = lists.create_list(self.conn, "Vender")
        vid = variant_id(self.conn, CID, "nonfoil")
        owned_before = owned(self.conn, vid)
        lists.add_item(self.conn, target["id"], vid, quantity=1)

        lists.delete_list(self.conn, target["id"])
        self.assertEqual(owned(self.conn, vid), owned_before)
        self.assertIsNotNone(
            self.conn.execute(
                "SELECT 1 FROM collection_items WHERE variant_id=?", (vid,)
            ).fetchone()
        )
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) AS n FROM custom_list_items").fetchone()["n"], 0
        )


class TestTransfer(EditorTestCase):
    def test_roundtrip_coleccion(self):
        text = transfer.export_collection_csv(self.conn)
        self.assertIn("scryfall_id", text)
        self.conn.execute("DELETE FROM collection_items")
        stats = transfer.import_collection_csv(self.conn, text, mode="merge")
        self.assertEqual(stats["imported"], 7)
        self.assertEqual(stats["errors"], [])
        self.assertEqual(
            self.conn.execute("SELECT SUM(quantity) FROM collection_items").fetchone()[0], 10
        )

    def test_merge_no_suma_cantidades(self):
        """Regresion: reimportar en merge no debe duplicar unidades."""
        text = transfer.export_collection_csv(self.conn)
        before_items = self.conn.execute("SELECT COUNT(*) FROM collection_items").fetchone()[0]
        before_units = self.conn.execute("SELECT SUM(quantity) FROM collection_items").fetchone()[0]

        first = transfer.import_collection_csv(self.conn, text, mode="merge")
        self.assertEqual(first["imported"], 0)
        self.assertEqual(first["duplicates"], 7)
        self.assertEqual(first["units"], 0)

        second = transfer.import_collection_csv(self.conn, text, mode="merge")
        self.assertEqual(second["imported"], 0)

        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM collection_items").fetchone()[0], before_items
        )
        self.assertEqual(
            self.conn.execute("SELECT SUM(quantity) FROM collection_items").fetchone()[0], before_units
        )

    def test_doble_roundtrip_coleccion(self):
        text = transfer.export_collection_csv(self.conn)
        self.conn.execute("DELETE FROM collection_items")
        transfer.import_collection_csv(self.conn, text, mode="merge")
        units1 = self.conn.execute("SELECT SUM(quantity) FROM collection_items").fetchone()[0]
        items1 = self.conn.execute("SELECT COUNT(*) FROM collection_items").fetchone()[0]

        transfer.import_collection_csv(self.conn, text, mode="merge")
        units2 = self.conn.execute("SELECT SUM(quantity) FROM collection_items").fetchone()[0]
        items2 = self.conn.execute("SELECT COUNT(*) FROM collection_items").fetchone()[0]

        self.assertEqual((units1, items1), (units2, items2))

    def test_modo_reemplazar(self):
        text = transfer.export_collection_csv(self.conn)
        self.conn.execute("DELETE FROM collection_items")
        stats = transfer.import_collection_csv(self.conn, text, mode="replace")
        self.assertEqual(stats["imported"], 7)

    def test_csv_invalido_no_corrompe(self):
        before = self.conn.execute("SELECT COUNT(*) AS n FROM collection_items").fetchone()["n"]
        stats = transfer.import_collection_csv(
            self.conn,
            "scryfall_id,finish,language,quantity\n"
            "no-existe,nonfoil,en,1\n"
            f"{CID},holo,en,1\n"
            f"{CID},nonfoil,en,0\n",
            mode="merge",
        )
        self.assertEqual(stats["imported"], 0)
        self.assertEqual(stats["skipped"], 3)
        self.assertEqual(len(stats["errors"]), 3)
        after = self.conn.execute("SELECT COUNT(*) AS n FROM collection_items").fetchone()["n"]
        self.assertEqual(after, before)

    def test_roundtrip_listas(self):
        target = lists.create_list(self.conn, "Vender")
        vid = variant_id(self.conn, CID, "nonfoil")
        lists.add_item(self.conn, target["id"], vid, quantity=2, notes="ojo")

        text = transfer.export_list_items_csv(self.conn)
        self.conn.execute("DELETE FROM custom_lists")
        stats = transfer.import_list_items_csv(self.conn, text, mode="merge")
        self.assertEqual(stats["imported"], 1)
        self.assertEqual(stats["units"], 2)
        self.assertEqual(len(lists.list_lists(self.conn)), 1)

    def test_zip_roundtrip(self):
        target = lists.create_list(self.conn, "Vender")
        vid = variant_id(self.conn, CID, "nonfoil")
        lists.add_item(self.conn, target["id"], vid, quantity=1)
        ignore_variant(self.conn, variant_id(self.conn, CID, "foil"), "no")

        data = transfer.export_zip(self.conn)
        self.assertGreater(len(data), 100)

        self.conn.execute("DELETE FROM collection_items")
        self.conn.execute("DELETE FROM custom_lists")
        self.conn.execute("DELETE FROM ignored_missing")

        result = transfer.import_zip(self.conn, data, mode="merge")
        self.assertEqual(result["collection"]["imported"], 7)
        self.assertEqual(result["list_items"]["imported"], 1)
        self.assertEqual(result["ignored"]["imported"], 1)
        self.assertEqual(len(lists.list_lists(self.conn)), 1)

    def test_zip_invalido(self):
        with self.assertRaises(ValueError):
            transfer.import_zip(self.conn, b"no soy un zip", mode="merge")

    def test_zip_sin_coleccion_falla(self):
        import io
        import zipfile

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as zf:
            zf.writestr("otra_cosa.txt", "hola")
        with self.assertRaises(ValueError):
            transfer.import_zip(self.conn, buffer.getvalue(), mode="merge")


class TestEditorApi(EditorTestCase):
    def setUp(self):
        super().setUp()
        self.api = Api(db_path=Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]))

    def call(self, method, path, query=None, body=None):
        return self.api.handle(method, path, query or {}, body or {})

    def test_anadir_y_quitar_por_api(self):
        vid = variant_id(self.conn, CID, "foil")
        status, payload, _ = self.call(
            "POST", "/api/collection/remove", body={"variant_id": vid}
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["owned"], 0)

        status, payload, _ = self.call(
            "POST", "/api/collection/add",
            body={"scryfall_id": CID, "finish": "foil", "language": "en", "quantity": 2},
        )
        self.assertEqual(status, 201)
        self.assertEqual(payload["owned"], 2)

    def test_ignorar_y_restaurar_por_api(self):
        vid = variant_id(self.conn, CID, "foil")
        self.call("POST", "/api/collection/remove", body={"variant_id": vid})
        status, payload, _ = self.call(
            "POST", "/api/missing/ignore", body={"variant_id": vid, "reason": "no"}
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ignored"])

        status, payload, _ = self.call("GET", "/api/missing/ignored")
        self.assertEqual(payload["total"], 1)

        status, payload, _ = self.call("POST", "/api/missing/restore", body={"variant_id": vid})
        self.assertFalse(payload["ignored"])

    def test_crud_listas_por_api(self):
        status, created, _ = self.call("POST", "/api/lists", body={"name": "Vender"})
        self.assertEqual(status, 201)
        list_id = created["id"]

        status, payload, _ = self.call("GET", "/api/lists")
        self.assertEqual(len(payload["items"]), 1)

        status, payload, _ = self.call("POST", f"/api/lists/{list_id}", body={"name": "Vender 2"})
        self.assertEqual(payload["name"], "Vender 2")

        status, payload, _ = self.call("DELETE", f"/api/lists/{list_id}")
        self.assertEqual(status, 200)

    def test_export_e_import_por_api(self):
        status, payload, headers = self.call("GET", "/api/export/collection.csv")
        self.assertEqual(status, 200)
        self.assertIn("text/csv", headers["Content-Type"])
        text = payload.decode("utf-8-sig")

        self.conn.execute("DELETE FROM collection_items")
        status, stats, _ = self.call(
            "POST", "/api/import/collection", body={"csv": text, "mode": "merge"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(stats["imported"], 7)
        self.assertIsNotNone(stats["backup"])

    def test_import_zip_por_api(self):
        data = transfer.export_zip(self.conn)
        self.conn.execute("DELETE FROM collection_items")
        status, result, _ = self.call(
            "POST", "/api/import/zip",
            body={"zip_base64": base64.b64encode(data).decode("ascii"), "mode": "merge"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["collection"]["imported"], 7)
        self.assertIsNotNone(result["backup"])

    def test_import_csv_vacio_falla(self):
        status, _, _ = self.call("POST", "/api/import/collection", body={})
        self.assertEqual(status, 400)

    def test_acabado_inexistente_da_mensaje_claro(self):
        status, payload, _ = self.call(
            "POST", "/api/collection/add",
            body={"scryfall_id": CID, "finish": "etched", "language": "en"},
        )
        self.assertEqual(status, 400)
        self.assertIn("acabado", payload["error"])

    def test_idioma_incorrecto_da_mensaje_claro(self):
        status, payload, _ = self.call(
            "POST", "/api/collection/add",
            body={"scryfall_id": CID, "finish": "nonfoil", "language": "ja"},
        )
        self.assertEqual(status, 400)
        self.assertIn("idioma", payload["error"])

    def test_merge_por_api_no_duplica(self):
        text = transfer.export_collection_csv(self.conn)
        before = self.conn.execute("SELECT SUM(quantity) FROM collection_items").fetchone()[0]
        status, stats, _ = self.call(
            "POST", "/api/import/collection", body={"csv": text, "mode": "merge"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(stats["imported"], 0)
        self.assertEqual(stats["duplicates"], 7)
        after = self.conn.execute("SELECT SUM(quantity) FROM collection_items").fetchone()[0]
        self.assertEqual(before, after)


class TestResolveVariant(EditorTestCase):
    def test_etched_no_disponible(self):
        # Cid (fin 216) solo tiene nonfoil y foil.
        with self.assertRaises(ValueError) as ctx:
            collection_ops.resolve_variant(self.conn, CID, "etched", "en", strict=True)
        self.assertIn("acabado", str(ctx.exception))
        self.assertIsNone(collection_ops.resolve_variant(self.conn, CID, "etched", "en"))

    def test_idioma_incorrecto(self):
        with self.assertRaises(ValueError) as ctx:
            collection_ops.resolve_variant(self.conn, CID, "nonfoil", "ja", strict=True)
        self.assertIn("idioma", str(ctx.exception))
        self.assertIsNone(collection_ops.resolve_variant(self.conn, CID, "nonfoil", "ja"))

    def test_crea_variante_valida(self):
        # Ultima (pss5) si tiene etched.
        self.conn.execute(
            "DELETE FROM variants WHERE scryfall_id=? AND finish='etched'", (ULTIMA,)
        )
        vid = collection_ops.resolve_variant(self.conn, ULTIMA, "etched", "en", strict=True)
        self.assertIsNotNone(vid)
        row = self.conn.execute(
            "SELECT finish, language FROM variants WHERE id=?", (vid,)
        ).fetchone()
        self.assertEqual((row["finish"], row["language"]), ("etched", "en"))

    def test_impresion_desconocida(self):
        with self.assertRaises(ValueError):
            collection_ops.resolve_variant(
                self.conn, "00000000-0000-4000-8000-000000000000", "nonfoil", "en", strict=True
            )


class TestArtcardsTransfer(EditorTestCase):
    def setUp(self):
        super().setUp()
        from app import artcards

        self.artcards = artcards
        # Estado limpio y determinista: partimos de cero art cards.
        self.conn.execute("DELETE FROM artcard_review")
        artcards.create_artcard(
            self.conn, name="Astro", set_code="afin", collector_number="1",
            variant="normal", language="en", quantity=1,
        )
        artcards.create_artcard(
            self.conn, name="Astro", set_code="afin", collector_number="1",
            variant="gold_stamped", language="en", quantity=1,
            signed_gold=True, status="confirmed",
        )
        artcards.create_artcard(
            self.conn, name="Amarant", set_code="afic", collector_number="2",
            variant="normal", language="en", quantity=2, status="discarded",
        )

    def _snapshot(self):
        return {
            (r["set_code"], r["collector_number"], r["variant"]): (
                r["status"], r["quantity"], r["signed_gold"]
            )
            for r in self.conn.execute("SELECT * FROM artcard_review")
        }

    def test_merge_no_duplica_artcards(self):
        data = transfer.export_zip(self.conn)
        before = self._snapshot()
        result = transfer.import_zip(self.conn, data, mode="merge")
        self.assertEqual(result["artcards"]["imported"], 0)
        self.assertEqual(result["artcards"]["duplicates"], 3)
        self.assertEqual(self._snapshot(), before)

    def test_replace_restaura_estado_y_campos(self):
        data = transfer.export_zip(self.conn)
        self.conn.execute("DELETE FROM artcard_review")
        result = transfer.import_zip(self.conn, data, mode="replace")
        self.assertEqual(result["artcards"]["imported"], 3)
        snap = self._snapshot()
        self.assertEqual(snap[("afin", "1", "gold_stamped")], ("confirmed", 1, 1))
        self.assertEqual(snap[("afic", "2", "normal")], ("discarded", 2, 0))
        self.assertEqual(snap[("afin", "1", "normal")], ("pending", 1, 0))

    def test_zip_dos_veces_no_cambia_nada(self):
        data = transfer.export_zip(self.conn)

        def snapshot():
            return (
                self.conn.execute("SELECT COUNT(*) FROM collection_items").fetchone()[0],
                self.conn.execute("SELECT SUM(quantity) FROM collection_items").fetchone()[0],
                self.conn.execute("SELECT COUNT(*) FROM custom_lists").fetchone()[0],
                self.conn.execute("SELECT COUNT(*) FROM custom_list_items").fetchone()[0],
                self.conn.execute("SELECT COUNT(*) FROM artcard_review").fetchone()[0],
            )

        before = snapshot()
        transfer.import_zip(self.conn, data, mode="merge")
        transfer.import_zip(self.conn, data, mode="merge")
        self.assertEqual(snapshot(), before)

    def test_replace_restaura_cantidades_exactas(self):
        text = transfer.export_collection_csv(self.conn)
        self.conn.execute("DELETE FROM collection_items")
        transfer.import_collection_csv(self.conn, text, mode="replace")
        self.assertEqual(
            self.conn.execute("SELECT SUM(quantity) FROM collection_items").fetchone()[0], 10
        )
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM collection_items").fetchone()[0], 7
        )


if __name__ == "__main__":
    unittest.main()
