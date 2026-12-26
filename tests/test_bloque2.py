# SPDX-License-Identifier: MIT
"""Pruebas del bloque 2: historial con deshacer, export/import por perfiles,
compartir y comparar, backup extra configurable y aviso de sets nuevos."""

from __future__ import annotations

import csv
import io
import os
import tempfile
import unittest
from pathlib import Path

from tests.helpers import ROOT, DbTestCase, load_fixture_cards

from app import (
    activity,
    artcards,
    backup,
    catalog,
    collection_ops,
    config,
    db,
    exports,
    groups,
    lists,
    newsets,
    share,
    transfer,
)
from app.server import Api


def variant_id(conn, sid, finish, language="en"):
    row = conn.execute(
        "SELECT id FROM variants WHERE scryfall_id=? AND finish=? AND language=?",
        (sid, finish, language),
    ).fetchone()
    return int(row["id"]) if row else None


def parse_csv(text: str) -> list[dict]:
    clean = text.lstrip("\ufeff")
    first = clean.splitlines()[0]
    delimiter = ";" if first.count(";") > first.count(",") else ","
    return [dict(r) for r in csv.DictReader(io.StringIO(clean), delimiter=delimiter)]


class BaseBloque2(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()

    def db_file(self) -> Path:
        return Path(self.conn.execute("PRAGMA database_list").fetchone()["file"])

    def api(self) -> Api:
        return Api(db_path=self.db_file())

    def units(self) -> int:
        return self.conn.execute(
            "SELECT COALESCE(SUM(quantity),0) FROM collection_items WHERE counts_as_owned=1"
        ).fetchone()[0]

    def items(self) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) FROM collection_items WHERE counts_as_owned=1"
        ).fetchone()[0]

    def snapshot_state(self) -> dict:
        return {
            "items": [
                tuple(r)
                for r in self.conn.execute(
                    "SELECT variant_id, quantity, condition, counts_as_owned FROM collection_items ORDER BY id"
                ).fetchall()
            ],
            "lists": self.conn.execute("SELECT COUNT(*) FROM custom_lists").fetchone()[0],
            "list_items": self.conn.execute("SELECT COUNT(*) FROM custom_list_items").fetchone()[0],
            "ignored": self.conn.execute("SELECT COUNT(*) FROM ignored_groups").fetchone()[0],
            "artcards": self.conn.execute(
                "SELECT COUNT(*) FROM artcard_review WHERE owned = 1"
            ).fetchone()[0],
        }


# --------------------------------------------------------------------------
# 1) Historial con deshacer / rehacer
# --------------------------------------------------------------------------
class TestActivityUndo(BaseBloque2):
    def latest(self) -> dict:
        return activity.list_activity(self.conn, limit=1)["items"][0]

    def test_anadir_y_deshacer(self):
        sid = load_fixture_cards()[0]["id"]
        vid = variant_id(self.conn, sid, "nonfoil")
        before = self.units()
        res = collection_ops.add_to_collection(self.conn, vid, quantity=2)
        self.assertIn("activity_id", res)
        self.assertEqual(self.units(), before + 2)
        entry = self.latest()
        self.assertEqual(entry["kind"], "collection_add")
        self.assertTrue(entry["undoable"])
        self.assertIn("Añadida ×2", entry["summary"])

        activity.undo(self.conn, res["activity_id"])
        self.assertEqual(self.units(), before)
        self.assertTrue(activity.get_activity(self.conn, res["activity_id"])["undone"])

        activity.redo(self.conn, res["activity_id"])
        self.assertEqual(self.units(), before + 2)
        self.assertFalse(activity.get_activity(self.conn, res["activity_id"])["undone"])

    def test_quitar_y_deshacer(self):
        sid = load_fixture_cards()[0]["id"]
        vid = variant_id(self.conn, sid, "nonfoil")
        before = self.snapshot_state()
        res = collection_ops.remove_variant(self.conn, vid)
        self.assertIn("activity_id", res)
        self.assertNotEqual(self.snapshot_state()["items"], before["items"])
        activity.undo(self.conn, res["activity_id"])
        self.assertEqual(self.snapshot_state()["items"], before["items"])

    def test_quitar_parcial_y_deshacer(self):
        sid = load_fixture_cards()[0]["id"]
        vid = variant_id(self.conn, sid, "nonfoil")
        collection_ops.add_to_collection(self.conn, vid, quantity=3)
        before = self.units()
        res = collection_ops.remove_variant(self.conn, vid, quantity=2)
        self.assertEqual(self.units(), before - 2)
        activity.undo(self.conn, res["activity_id"])
        self.assertEqual(self.units(), before)

    def test_editar_y_borrar_ejemplar(self):
        row = self.conn.execute(
            "SELECT id FROM collection_items WHERE counts_as_owned=1 LIMIT 1"
        ).fetchone()
        item_id = int(row["id"])
        before_qty = self.conn.execute(
            "SELECT quantity FROM collection_items WHERE id=?", (item_id,)
        ).fetchone()["quantity"]
        res = collection_ops.update_item(self.conn, item_id, quantity=before_qty + 4)
        activity.undo(self.conn, res["activity_id"])
        self.assertEqual(
            self.conn.execute("SELECT quantity FROM collection_items WHERE id=?", (item_id,)).fetchone()["quantity"],
            before_qty,
        )

        before_items = self.items()
        res2 = collection_ops.delete_item(self.conn, item_id)
        self.assertEqual(self.items(), before_items - 1)
        activity.undo(self.conn, res2["activity_id"])
        self.assertEqual(self.items(), before_items)
        self.assertIsNotNone(
            self.conn.execute("SELECT 1 FROM collection_items WHERE id=?", (item_id,)).fetchone()
        )

    def test_ignorar_y_restaurar_grupo(self):
        data = groups.missing_groups(self.conn, per_page=1)
        gk = data["items"][0]["group_key"]
        finish = data["items"][0]["missing_finishes"][0]
        res = groups.ignore_group(self.conn, gk, finish, "no")
        self.assertEqual(self.snapshot_state()["ignored"], 1)
        activity.undo(self.conn, res["activity_id"])
        self.assertEqual(self.snapshot_state()["ignored"], 0)

        res2 = groups.restore_group(conn=self.conn, group_key_value=gk, finish=finish)
        self.assertNotIn("activity_id", res2)  # no habia nada que restaurar
        res3 = groups.ignore_group(self.conn, gk, finish, "no")
        res4 = groups.restore_group(self.conn, gk, finish)
        self.assertIn("activity_id", res4)
        self.assertEqual(self.snapshot_state()["ignored"], 0)
        activity.undo(self.conn, res4["activity_id"])
        self.assertEqual(self.snapshot_state()["ignored"], 1)
        self.assertNotEqual(res3["activity_id"], res4["activity_id"])

    def test_restaurar_todos_los_acabados(self):
        data = groups.missing_groups(self.conn, per_page=1)
        gk = data["items"][0]["group_key"]
        for finish in data["items"][0]["missing_finishes"]:
            groups.ignore_group(self.conn, gk, finish, "no")
        before = self.snapshot_state()["ignored"]
        res = groups.restore_group_all(self.conn, gk)
        self.assertEqual(self.snapshot_state()["ignored"], 0)
        activity.undo(self.conn, res["activity_id"])
        self.assertEqual(self.snapshot_state()["ignored"], before)

    def test_listas_crear_renombrar_borrar(self):
        created = lists.create_list(self.conn, "Temporal")
        self.assertIn("activity_id", created)
        renamed = lists.rename_list(self.conn, created["id"], "Temporal 2")
        activity.undo(self.conn, renamed["activity_id"])
        self.assertEqual(
            self.conn.execute("SELECT name FROM custom_lists WHERE id=?", (created["id"],)).fetchone()["name"],
            "Temporal",
        )
        vid = variant_id(self.conn, load_fixture_cards()[0]["id"], "nonfoil")
        lists.add_item(self.conn, created["id"], vid, quantity=1)
        self.assertEqual(lists.get_list(self.conn, created["id"])["items"], 1)
        ok = lists.delete_list(self.conn, created["id"])
        self.assertTrue(ok)
        self.assertIsNone(lists.get_list(self.conn, created["id"]))
        entry = self.latest()
        self.assertEqual(entry["kind"], "list_delete")
        activity.undo(self.conn, entry["id"])
        restored = lists.get_list(self.conn, created["id"])
        self.assertIsNotNone(restored)
        self.assertEqual(restored["name"], "Temporal")
        self.assertEqual(restored["items"], 1)

    def test_listas_elementos_y_mover(self):
        target = lists.create_list(self.conn, "Vender")
        other = lists.create_list(self.conn, "Repetidas")
        vid = variant_id(self.conn, load_fixture_cards()[0]["id"], "nonfoil")
        added = lists.add_item(self.conn, target["id"], vid, quantity=2, notes="ojo")
        activity.undo(self.conn, added["activity_id"])
        self.assertEqual(lists.list_items(self.conn, target["id"]), [])

        added = lists.add_item(self.conn, target["id"], vid, quantity=2)
        updated = lists.update_item(self.conn, added["id"], quantity=5)
        activity.undo(self.conn, updated["activity_id"])
        self.assertEqual(lists.get_item(self.conn, added["id"])["quantity"], 2)

        moved = lists.move_item(self.conn, added["id"], other["id"], quantity=1)
        self.assertEqual(lists.list_items(self.conn, target["id"])[0]["quantity"], 1)
        activity.undo(self.conn, moved["activity_id"])
        self.assertEqual(lists.list_items(self.conn, target["id"])[0]["quantity"], 2)
        self.assertEqual(lists.list_items(self.conn, other["id"]), [])

        deleted = lists.delete_item(self.conn, added["id"])
        self.assertTrue(deleted)
        entry = self.latest()
        self.assertEqual(entry["kind"], "list_item_delete")
        activity.undo(self.conn, entry["id"])
        self.assertEqual(len(lists.list_items(self.conn, target["id"])), 1)

    def test_mover_a_coleccion_y_deshacer(self):
        target = lists.create_list(self.conn, "Vender")
        vid = variant_id(self.conn, load_fixture_cards()[0]["id"], "foil")
        added = lists.add_item(self.conn, target["id"], vid, quantity=2)
        before_units = self.units()
        res = lists.move_item_to_collection(self.conn, added["id"], quantity=1)
        self.assertEqual(self.units(), before_units + 1)
        self.assertIn("activity_id", res)
        self.assertEqual(lists.get_item(self.conn, added["id"])["quantity"], 1)
        activity.undo(self.conn, res["activity_id"])
        self.assertEqual(self.units(), before_units)
        self.assertEqual(lists.get_item(self.conn, added["id"])["quantity"], 2)

    def test_arte_owned_y_deshacer(self):
        rows = artcards.list_artcards(self.conn)
        art = [r for r in rows if not r["owned"]][0]
        updated = artcards.update_artcard(self.conn, art["id"], owned=True)
        self.assertIn("activity_id", updated)
        self.assertTrue(artcards.get_artcard(self.conn, art["id"])["owned"])
        activity.undo(self.conn, updated["activity_id"])
        self.assertFalse(artcards.get_artcard(self.conn, art["id"])["owned"])
        redone = activity.redo(self.conn, updated["activity_id"])
        self.assertTrue(artcards.get_artcard(self.conn, art["id"])["owned"])
        self.assertEqual(redone["id"], updated["activity_id"])

    def test_importacion_y_reset_no_se_registran(self):
        before = activity.list_activity(self.conn)["total"]
        self.import_fixture()
        collection_ops.reset_collection(self.conn)
        self.assertEqual(activity.list_activity(self.conn)["total"], before)

    def test_errores_de_undo(self):
        with self.assertRaises(ValueError):
            activity.undo(self.conn, 999999)
        res = lists.create_list(self.conn, "Otra")
        activity.undo(self.conn, res["activity_id"])
        with self.assertRaises(ValueError):
            activity.undo(self.conn, res["activity_id"])  # ya deshecha

        # rehacer una que no esta deshecha
        created = lists.create_list(self.conn, "No deshecha")
        with self.assertRaises(ValueError):
            activity.redo(self.conn, created["activity_id"])

        # rehacer la deshecha funciona y deja de estar deshecha
        activity.redo(self.conn, res["activity_id"])
        self.assertFalse(activity.get_activity(self.conn, res["activity_id"])["undone"])

    def test_api_historial_undo_redo(self):
        api = self.api()
        created = api.handle("POST", "/api/lists", {}, {"name": "API lista"})[1]
        status, listing, _ = api.handle("GET", "/api/activity", {"limit": "10"}, {})
        self.assertEqual(status, 200)
        self.assertGreaterEqual(listing["total"], 1)
        first = listing["items"][0]
        self.assertEqual(first["kind"], "list_create")

        status, undone, _ = api.handle("POST", f"/api/activity/{first['id']}/undo", {}, {})
        self.assertEqual(status, 200)
        self.assertTrue(undone["ok"])
        self.assertTrue(undone["activity"]["undone"])
        import sqlite3

        conn = self.db_file()
        check = sqlite3.connect(str(conn))
        exists = check.execute(
            "SELECT 1 FROM custom_lists WHERE id=?", (created["id"],)
        ).fetchone()
        check.close()
        self.assertIsNone(exists)

        status, redone, _ = api.handle("POST", f"/api/activity/{first['id']}/redo", {}, {})
        self.assertEqual(status, 200)
        self.assertFalse(redone["activity"]["undone"])

        status, _, _ = api.handle("POST", "/api/activity/999999/undo", {}, {})
        self.assertEqual(status, 400)


# --------------------------------------------------------------------------
# 2) Exportar / importar por perfiles
# --------------------------------------------------------------------------
def signature(conn) -> dict:
    rows = conn.execute(
        """SELECT v.scryfall_id, v.finish, v.language, ci.quantity
           FROM collection_items ci JOIN variants v ON v.id = ci.variant_id
           WHERE ci.counts_as_owned = 1"""
    ).fetchall()
    out: dict = {}
    for r in rows:
        key = (r["scryfall_id"], r["finish"], r["language"])
        out[key] = out.get(key, 0) + int(r["quantity"])
    return out


class TestExportProfiles(BaseBloque2):
    def test_perfiles_disponibles(self):
        for name in ("own", "manabox", "moxfield", "archidekt", "deckbox",
                     "cardmarket_api", "cardmarket_list"):
            self.assertIn(name, exports.PROFILES)
        self.assertEqual(exports.resolve_profile(""), "own")
        self.assertEqual(exports.resolve_profile("ManaBox"), "manabox")
        self.assertEqual(exports.resolve_profile("moxfield"), "moxfield")
        with self.assertRaises(ValueError):
            exports.resolve_profile("inventado")

    def test_cabeceras_de_cada_perfil(self):
        expected = {
            "manabox": "Name,Set code,Set name,Collector number,Foil,Rarity,Quantity,ManaBox ID,Scryfall ID",
            "moxfield": "Count,Tradelist Count,Name,Edition,Condition,Language,Foil,Tags,Last Modified,Collector Number",
            "archidekt": "Quantity,Name,Finish,Condition,Date Added,Language,Purchase Price,Tags,Edition Name,Edition Code",
            "deckbox": "Count,Tradelist Count,Name,Edition,Edition Code,Card Number,Condition,Language,Foil,Signed",
            "cardmarket_api": "idProduct;amount;price;idLanguage;condition;isFoil;isSigned;isAltered;isPlayset;isReverseHolo;isFirstEd;comments",
            "cardmarket_list": "Name,Set,Language,Condition,Quantity,Price,Comment,IsFoil,IsSigned",
        }
        for fmt, header in expected.items():
            result = exports.export_cards(self.conn, fmt)
            first_line = result["text"].splitlines()[0]
            self.assertTrue(first_line.startswith(header), f"{fmt}: {first_line}")
            self.assertEqual(result["format"], fmt)
            self.assertGreater(result["rows"], 0)

    def test_valores_moxfield_y_archidekt(self):
        rows = parse_csv(exports.export_cards(self.conn, "moxfield")["text"])
        self.assertTrue(all(r["Condition"] == "Near Mint" for r in rows))
        self.assertTrue(all(r["Language"] == "English" for r in rows))
        self.assertEqual({r["Foil"] for r in rows}, {"", "foil"})
        self.assertTrue(all(r["Edition"] == r["Edition"].lower() for r in rows))

        arch = parse_csv(exports.export_cards(self.conn, "archidekt")["text"])
        self.assertEqual({r["Finish"] for r in arch}, {"Normal", "Foil"})
        self.assertTrue(all(r["Condition"] == "NM" for r in arch))
        self.assertTrue(all(r["Scryfall ID"] for r in arch))

    def test_cardmarket_api_semicolon_y_columnas(self):
        result = exports.export_cards(self.conn, "cardmarket_api")
        rows = parse_csv(result["text"])
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(row["idLanguage"], "1")
            self.assertEqual(row["condition"], "NM")
            self.assertIn(row["isFoil"], ("0", "1"))
            self.assertRegex(row["idProduct"], r"^\d+$")
        # El catalogo de prueba no trae cardmarket_id: aviso y 0.
        self.assertTrue(any("idProduct" in w for w in result["warnings"]))
        self.assertTrue(all(r["idProduct"] == "0" for r in rows))

    def test_cardmarket_listado(self):
        rows = parse_csv(exports.export_cards(self.conn, "cardmarket_list")["text"])
        self.assertTrue(rows)
        self.assertEqual({r["IsFoil"] for r in rows}, {"Y", "N"})
        self.assertTrue(all(r["Condition"] == "Near Mint" for r in rows))
        self.assertTrue(all(r["IsSigned"] == "N" for r in rows))

    def test_export_repetidas_y_faltantes(self):
        repeated = exports.export_cards(self.conn, "manabox", repeated=True)
        rows = parse_csv(repeated["text"])
        self.assertTrue(rows)
        self.assertEqual(len(rows), len(exports.collection_rows(self.conn, repeated=True)))
        self.assertLess(len(rows), len(exports.collection_rows(self.conn)))
        self.assertIn("repetidas", repeated["filename"])

        missing = exports.export_cards(self.conn, "moxfield", scope="missing")
        self.assertIn("faltantes", missing["filename"])
        self.assertGreater(missing["rows"], 0)

    def test_roundtrip_cada_perfil(self):
        for fmt in ("own", "manabox", "moxfield", "archidekt", "deckbox",
                    "cardmarket_list"):
            with self.subTest(fmt=fmt):
                before = signature(self.conn)
                result = exports.export_cards(self.conn, fmt)
                self.conn.execute("DELETE FROM collection_items")
                stats = transfer.import_collection_csv(self.conn, result["text"], mode="merge")
                self.assertEqual(stats["error_count"], 0, f"{fmt}: {stats['errors']}")
                self.assertEqual(stats["rejected_not_ff"], 0, fmt)
                self.assertEqual(signature(self.conn), before, fmt)

    def test_cardmarket_api_ida_y_vuelta_con_idproduct(self):
        sid = "99999999-0000-4000-8000-0000000000b2"
        card = {
            "id": sid, "oracle_id": "99999999-0000-4000-8000-0000000000b3",
            "name": "Carta con idProduct", "set": "fin", "set_name": "Final Fantasy",
            "set_type": "expansion", "collector_number": "950", "rarity": "rare",
            "layout": "normal", "lang": "en", "finishes": ["nonfoil", "foil"],
            "promo": False, "promo_types": [], "digital": False,
            "prices": {"eur": "3.00", "eur_foil": "6.00"},
            "cardmarket_id": 4242,
        }
        catalog.upsert_printing(self.conn, card, inclusion_source="set")
        self.conn.execute("DELETE FROM collection_items")
        collection_ops.add_to_collection(self.conn, variant_id(self.conn, sid, "nonfoil"), 2)
        collection_ops.add_to_collection(self.conn, variant_id(self.conn, sid, "foil"), 1)

        result = exports.export_cards(self.conn, "cardmarket_api")
        rows = parse_csv(result["text"])
        self.assertEqual({r["idProduct"] for r in rows}, {"4242"})
        self.assertEqual(result["warnings"], [])
        by_foil = {r["isFoil"]: r for r in rows}
        self.assertEqual(by_foil["0"]["amount"], "2")
        self.assertEqual(by_foil["1"]["amount"], "1")

        before = signature(self.conn)
        self.conn.execute("DELETE FROM collection_items")
        stats = transfer.import_collection_csv(self.conn, result["text"], mode="merge")
        self.assertEqual(stats["error_count"], 0, stats["errors"])
        self.assertEqual(signature(self.conn), before)

    def test_import_normaliza_condiciones_idiomas_y_finish(self):
        text = (
            "Name,Edition Code,Collector Number,Finish,Condition,Language,Count\n"
            "Cid Timeless Artificer,fin,216,Etched,LP,Japanese,2\n"
        )
        # no hay etched en fin 216 -> error de acabado, pero se parsea bien
        stats = transfer.import_collection_csv(self.conn, text, mode="merge")
        self.assertEqual(stats["imported"], 0)
        self.assertIn("acabado", stats["errors"][0])

        text = (
            "Name,Edition Code,Collector Number,Finish,Condition,Language,Count,Tradelist Count\n"
            "\"Cid, Timeless Artificer\",fin,216,Foil,Lightly Played,English,2,5\n"
        )
        stats = transfer.import_collection_csv(self.conn, text, mode="merge")
        self.assertEqual(stats["error_count"], 0, stats["errors"])
        self.assertEqual(stats["imported"], 1)
        row = self.conn.execute(
            """SELECT ci.quantity, ci.condition, v.finish, v.language
               FROM collection_items ci JOIN variants v ON v.id = ci.variant_id
               WHERE ci.condition = 'lightly_played' ORDER BY ci.id DESC LIMIT 1"""
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["quantity"], 2)
        self.assertEqual(row["condition"], "lightly_played")
        self.assertEqual(row["finish"], "foil")
        self.assertEqual(row["language"], "en")

    def test_foil_vacio_es_nonfoil(self):
        text = (
            "Name,Edition,Collector Number,Foil,Count,Language,Condition\n"
            "\"Cid, Timeless Artificer\",fin,216,,1,English,Near Mint\n"
        )
        self.conn.execute("DELETE FROM collection_items")
        stats = transfer.import_collection_csv(self.conn, text, mode="merge")
        self.assertEqual(stats["error_count"], 0, stats["errors"])
        self.assertEqual(stats["imported"], 1)
        row = self.conn.execute(
            "SELECT v.finish FROM collection_items ci JOIN variants v ON v.id=ci.variant_id ORDER BY ci.id DESC LIMIT 1"
        ).fetchone()
        self.assertEqual(row["finish"], "nonfoil")

    def test_cardmarket_listado_roundtrip_con_nombre_y_set(self):
        text = (
            "Name,Set,Language,Condition,Quantity,Price,Comment,IsFoil,IsSigned\n"
            "\"Cid, Timeless Artificer\",fin,English,Near Mint,1,7.27,,N,N\n"
        )
        self.conn.execute("DELETE FROM collection_items")
        stats = transfer.import_collection_csv(self.conn, text, mode="merge")
        self.assertEqual(stats["error_count"], 0, stats["errors"])
        self.assertEqual(stats["imported"], 1)

    def test_api_export_con_formato(self):
        api = self.api()
        status, payload, headers = api.handle("GET", "/api/export/collection.csv", {"format": "manabox"}, {})
        self.assertEqual(status, 200)
        self.assertIn("text/csv", headers["Content-Type"])
        self.assertIn("coleccion-manabox.csv", headers["Content-Disposition"])
        self.assertTrue(payload.decode("utf-8-sig").startswith("Name,Set code"))

        status, payload, headers = api.handle("GET", "/api/export/collection.csv", {}, {})
        self.assertEqual(status, 200)
        self.assertIn("coleccion.csv", headers["Content-Disposition"])
        self.assertTrue(payload.decode("utf-8-sig").startswith("scryfall_id,"))

        status, payload, headers = api.handle(
            "GET", "/api/export/collection.csv", {"format": "moxfield", "repeated": "1"}, {}
        )
        self.assertEqual(status, 200)
        self.assertIn("repetidas-moxfield.csv", headers["Content-Disposition"])

        status, payload, headers = api.handle("GET", "/api/export/collection.csv", {"format": "nope"}, {})
        self.assertEqual(status, 400)

        status, payload, headers = api.handle("GET", "/api/missing/export.csv", {"format": "moxfield"}, {})
        self.assertEqual(status, 200)
        self.assertIn("faltantes-moxfield.csv", headers["Content-Disposition"])
        self.assertTrue(payload.decode("utf-8-sig").startswith("Count,Tradelist Count"))

        status, payload, headers = api.handle("GET", "/api/missing/export.csv", {}, {})
        self.assertEqual(status, 200)
        self.assertTrue(payload.decode("utf-8-sig").startswith("group_key,Set code"))


# --------------------------------------------------------------------------
# 3) Compartir y comparar
# --------------------------------------------------------------------------
class TestShareAndCompare(BaseBloque2):
    def test_ficha_html_autocontenida(self):
        text = share.build_share_html(self.conn, "collection")
        self.assertIn("<!DOCTYPE html>", text)
        self.assertIn("<style>", text)
        self.assertNotIn("<script", text.lower())
        self.assertIn("viewport", text)
        self.assertIn("Mi colección", text)
        self.assertIn("Cid, Timeless Artificer", text)
        self.assertIn("€", text)

    def test_ficha_html_escapada(self):
        self.conn.execute(
            "UPDATE printings SET name = ? WHERE scryfall_id = ?",
            ("<script>alert(1)</script> & Cía", "11111111-1111-4111-8111-111111111111"),
        )
        text = share.build_share_html(self.conn, "collection")
        self.assertNotIn("<script>alert(1)</script>", text)
        self.assertIn("&lt;script&gt;", text)

    def test_ficha_faltantes_y_repetidas(self):
        missing = share.build_share_html(self.conn, "missing")
        self.assertIn("Cartas que me faltan", missing)
        repeated = share.build_share_html(self.conn, "repeated")
        self.assertIn("Cartas repetidas", repeated)

    def test_api_share_html(self):
        api = self.api()
        status, payload, headers = api.handle("GET", "/api/share/collection.html", {"scope": "collection"}, {})
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertIn(b"<!DOCTYPE html>", payload)
        status, payload, headers = api.handle("GET", "/api/share/collection.html", {"scope": "missing"}, {})
        self.assertIn("faltantes", headers["Content-Disposition"])

    def _friend_csv(self) -> str:
        # Tiene: Cid nonfoil (ya lo tengo), Terra (ya lo tengo) y una carta que no tengo.
        return (
            "Name,Set code,Collector number,Foil,Quantity,Language,Scryfall ID\n"
            "\"Cid, Timeless Artificer\",fin,216,normal,1,en,11111111-1111-4111-8111-111111111111\n"
            "\"K'rrik, Son of Yawgmoth\",fca,36,foil,1,en,88888888-8888-4888-8888-888888888881\n"
            "Colossus Hammer,sld,1866,normal,1,en,\n"
        )

    def test_comparar_basico(self):
        before = signature(self.conn)
        result = share.compare_csv(self.conn, self._friend_csv())
        self.assertEqual(signature(self.conn), before)  # no toca mi coleccion
        self.assertEqual(result["error_count"], 0, result["errors"])
        names_friend_only = {i["name"] for i in result["friend_only"]}
        self.assertIn("Colossus Hammer", names_friend_only)
        self.assertEqual(result["matched"], 2)  # Cid nonfoil y K'rrik foil
        self.assertTrue(result["mine_only"])
        mine_only_names = {i["name"] for i in result["mine_only"]}
        self.assertNotIn("K'rrik, Son of Yawgmoth", mine_only_names)

    def test_comparar_guarda_lista(self):
        result = share.compare_csv(self.conn, self._friend_csv(), save_list="Amigo")
        self.assertIsNotNone(result["saved_list"])
        self.assertEqual(result["saved_list"]["name"], "Amigo")
        self.assertGreaterEqual(result["saved_list"]["items"], 1)
        target = self.conn.execute("SELECT id FROM custom_lists WHERE name='Amigo'").fetchone()
        items = lists.list_items(self.conn, int(target["id"]))
        names = {i["name"] for i in items}
        self.assertIn("Colossus Hammer", names)

    def test_comparar_csv_invalido(self):
        result = share.compare_csv(self.conn, "foo,bar\n1,2\n")
        self.assertGreater(result["error_count"], 0)
        self.assertEqual(result["friend_only"], [])

    def test_api_compare(self):
        api = self.api()
        status, payload, _ = api.handle("POST", "/api/compare", {}, {"csv": self._friend_csv()})
        self.assertEqual(status, 200)
        self.assertIn("friend_only", payload)
        self.assertIn("mine_only", payload)
        status, payload, _ = api.handle(
            "POST", "/api/compare", {}, {"csv": self._friend_csv(), "save_list": "Lista amigo"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["saved_list"]["name"], "Lista amigo")
        status, payload, _ = api.handle("POST", "/api/compare", {}, {})
        self.assertEqual(status, 400)


# --------------------------------------------------------------------------
# 4) Backup a carpeta local configurable
# --------------------------------------------------------------------------
class TestBackupExtraDir(BaseBloque2):
    def setUp(self):
        super().setUp()
        self._old_settings = os.environ.get("FFMTG_SETTINGS_FILE")
        self._settings_dir = tempfile.TemporaryDirectory(prefix="ffmtg-settings-")
        os.environ["FFMTG_SETTINGS_FILE"] = str(Path(self._settings_dir.name) / "settings.json")
        self.extra = Path(self._settings_dir.name) / "extra-backups"

    def tearDown(self):
        if self._old_settings is None:
            os.environ.pop("FFMTG_SETTINGS_FILE", None)
        else:
            os.environ["FFMTG_SETTINGS_FILE"] = self._old_settings
        self._settings_dir.cleanup()
        super().tearDown()

    def test_copia_extra_se_crea_y_copia(self):
        config.save_settings({"backup_extra_dir": str(self.extra)})
        dest = backup.backup_database(reason="prueba", keep=5, db_path=self.db_file())
        self.assertIsNotNone(dest)
        copied = self.extra / dest.name
        self.assertTrue(copied.exists())
        self.assertEqual(copied.stat().st_size, dest.stat().st_size)
        self.assertEqual(backup.last_extra()["path"], str(copied))
        self.assertIsNone(backup.last_extra()["error"])

    def test_sin_carpeta_configurada_no_copia(self):
        config.save_settings({"backup_extra_dir": ""})
        dest = backup.backup_database(reason="prueba", keep=5, db_path=self.db_file())
        self.assertIsNotNone(dest)
        self.assertIsNone(backup.last_extra()["path"])
        self.assertIsNone(backup.last_extra()["dir"])
        self.assertFalse(self.extra.exists())

    def test_fallo_de_copia_extra_no_rompe_el_backup(self):
        blocker = Path(self._settings_dir.name) / "bloqueo"
        blocker.write_text("no soy una carpeta", encoding="utf-8")
        config.save_settings({"backup_extra_dir": str(blocker / "sub")})
        dest = backup.backup_database(reason="prueba", keep=5, db_path=self.db_file())
        self.assertIsNotNone(dest)
        self.assertTrue(dest.exists())
        self.assertIsNone(backup.last_extra()["path"])
        self.assertIn("no se pudo copiar", backup.last_extra()["error"])

    def test_backup_before_write_tambien_copia(self):
        config.save_settings({"backup_extra_dir": str(self.extra)})
        dest = backup.backup_before_write("test", conn=self.conn)
        self.assertIsNotNone(dest)
        self.assertTrue((self.extra / dest.name).exists())

    def test_probar_carpeta(self):
        ok = backup.test_extra_dir(str(self.extra))
        self.assertTrue(ok["ok"])
        self.assertTrue(self.extra.exists())
        blocker = Path(self._settings_dir.name) / "fichero"
        blocker.write_text("x", encoding="utf-8")
        bad = backup.test_extra_dir(str(blocker / "sub"))
        self.assertFalse(bad["ok"])
        self.assertTrue(bad["error"])
        self.assertFalse(backup.test_extra_dir("")["ok"])

    def test_api_ajustes_y_prueba(self):
        api = self.api()
        status, payload, _ = api.handle("GET", "/api/settings", {}, {})
        self.assertEqual(status, 200)
        self.assertEqual(payload["backup_extra_dir"], "")

        status, payload, _ = api.handle(
            "POST", "/api/settings", {}, {"backup_extra_dir": str(self.extra)}
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["backup_extra_dir"], str(self.extra))
        self.assertEqual(config.load_settings()["backup_extra_dir"], str(self.extra))

        status, payload, _ = api.handle(
            "POST", "/api/backups/extra/test", {}, {"dir": str(self.extra)}
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])

        status, listing, _ = api.handle("GET", "/api/backups", {}, {})
        self.assertEqual(status, 200)
        self.assertEqual(listing["extra_dir"], str(self.extra))
        self.assertIn("last_extra", listing)

        status, payload, _ = api.handle("POST", "/api/settings", {}, {"backup_extra_dir": ""})
        self.assertEqual(payload["backup_extra_dir"], "")
        status, payload, _ = api.handle("POST", "/api/settings", {}, {"nada": 1})
        self.assertEqual(status, 400)


# --------------------------------------------------------------------------
# 5) Aviso de sets nuevos
# --------------------------------------------------------------------------
class FakeSetsClient:
    def __init__(self, sets=None, fail=False):
        self._sets = sets or []
        self._fail = fail

    def sets(self):
        if self._fail:
            raise RuntimeError("sin red simulada")
        return self._sets


class TestNewSets(BaseBloque2):
    def test_detecta_sets_ff_nuevos(self):
        sets = [
            {"code": "fin", "name": "Final Fantasy", "set_type": "expansion"},
            {"code": "fxx", "name": "Final Fantasy: Resurgence", "set_type": "expansion"},
            {"code": "fyy", "name": "Algo sin relacion", "set_type": "expansion",
             "parent_set_code": "fic"},
            {"code": "zzz", "name": "Otro juego", "set_type": "expansion"},
        ]
        result = newsets.detect_new_sets(self.conn, FakeSetsClient(sets))
        self.assertTrue(result["ok"])
        codes = {s["code"] for s in result["new_sets"]}
        self.assertEqual(codes, {"fxx", "fyy"})
        self.assertEqual(result["count"], 2)
        stored = newsets.stored_result(self.conn)
        self.assertEqual(stored["count"], 2)
        self.assertEqual({s["code"] for s in stored["sets"]}, {"fxx", "fyy"})

    def test_sin_red_no_falla_ni_cambia_ultimo_chequeo(self):
        result = newsets.detect_new_sets(self.conn, FakeSetsClient(fail=True))
        self.assertFalse(result["ok"])
        self.assertEqual(result["count"], 0)
        self.assertIn("sin red", result["error"])
        self.assertIsNone(db.get_meta(self.conn, "new_sets_last_check"))

    def test_chequeo_solo_si_toca(self):
        client = FakeSetsClient([{"code": "fxx", "name": "Final Fantasy X", "set_type": "expansion"}])
        self.assertTrue(newsets.is_due(self.conn, 24))
        first = newsets.check_if_due(self.conn, client, hours=24, enabled=True)
        self.assertIsNotNone(first)
        self.assertEqual(first["count"], 1)
        self.assertIsNone(newsets.check_if_due(self.conn, client, hours=24, enabled=True))
        self.assertFalse(newsets.is_due(self.conn, 24))
        self.assertTrue(newsets.is_due(self.conn, 0))
        # desactivado: no hace nada
        self.assertIsNone(newsets.check_if_due(self.conn, client, hours=0, enabled=False))

    def test_summary_incluye_sets_nuevos(self):
        api = self.api()
        newsets.detect_new_sets(
            self.conn,
            FakeSetsClient([{"code": "fxx", "name": "Final Fantasy X", "set_type": "expansion"}]),
        )
        status, payload, _ = api.handle("GET", "/api/summary", {}, {})
        self.assertEqual(status, 200)
        self.assertIn("new_sets", payload)
        self.assertEqual(payload["new_sets"]["count"], 1)

    def test_api_sets_check_con_cliente_simulado(self):
        import app.server as server_mod

        original = server_mod.ScryfallClient
        try:
            server_mod.ScryfallClient = lambda **kwargs: FakeSetsClient(
                [{"code": "fzz", "name": "Final Fantasy Z", "set_type": "expansion"}]
            )
            api = self.api()
            status, payload, _ = api.handle("POST", "/api/sets/check", {}, {})
            self.assertEqual(status, 200)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["count"], 1)

            server_mod.ScryfallClient = lambda **kwargs: FakeSetsClient(fail=True)
            status, payload, _ = api.handle("POST", "/api/sets/check", {}, {})
            self.assertEqual(status, 200)
            self.assertFalse(payload["ok"])
        finally:
            server_mod.ScryfallClient = original


# --------------------------------------------------------------------------
# 6) UI estática del bloque 2
# --------------------------------------------------------------------------
class TestUiBloque2(unittest.TestCase):
    def setUp(self):
        self.html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.css = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")

    def test_toast_con_deshacer(self):
        self.assertIn("toast-action", self.js)
        self.assertIn("toastWithUndo", self.js)
        self.assertIn("data-undo-activity", self.js)
        self.assertIn("/api/activity/", self.js)
        self.assertIn(".toast-action", self.css)

    def test_panel_historial(self):
        self.assertIn('id="activity-list"', self.html)
        self.assertIn('id="activity-reload"', self.html)
        self.assertIn("function loadActivity", self.js)
        self.assertIn("data-activity-undo", self.js)
        self.assertIn("data-activity-redo", self.js)
        self.assertIn("Historial de acciones", self.html)
        self.assertIn(".activity-row", self.css)

    def test_selector_de_formato_exportacion(self):
        for fmt in ("manabox", "moxfield", "archidekt", "deckbox",
                    "cardmarket_api", "cardmarket_list"):
            self.assertIn(f'value="{fmt}"', self.html)
        self.assertIn('id="collection-export-format"', self.html)
        self.assertIn('id="export-format"', self.html)
        self.assertIn('id="missing-export-format"', self.html)
        self.assertIn("function updateExportLinks", self.js)
        self.assertIn("function initExportFormats", self.js)
        self.assertIn("/api/export/collection.csv", self.html)
        self.assertIn("repeated=1", self.js)

    def test_pestana_compartir(self):
        self.assertIn('data-tab="compartir"', self.html)
        self.assertIn('id="tab-compartir"', self.html)
        self.assertIn('id="share-scope"', self.html)
        self.assertIn('id="share-download"', self.html)
        self.assertIn("/api/share/collection.html", self.html)
        self.assertIn('id="compare-file"', self.html)
        self.assertIn('id="compare-btn"', self.html)
        self.assertIn('id="compare-result"', self.html)
        self.assertIn("function renderCompare", self.js)
        self.assertIn("/api/compare", self.js)
        self.assertIn("Guardar como lista", self.js)
        self.assertIn(".cmp-row", self.css)

    def test_backup_extra_en_avanzado(self):
        self.assertIn('id="backup-extra-dir"', self.html)
        self.assertIn('id="backup-extra-save"', self.html)
        self.assertIn('id="backup-extra-test"', self.html)
        self.assertIn("/api/backups/extra/test", self.js)
        self.assertIn("/api/settings", self.js)
        self.assertIn("loadBackupSettings", self.js)

    def test_sets_nuevos(self):
        self.assertIn('id="new-sets-banner"', self.html)
        self.assertIn('id="new-sets-check-btn"', self.html)
        self.assertIn("renderNewSetsBanner", self.js)
        self.assertIn("/api/sets/check", self.js)
        self.assertIn("Sincronizar sets nuevos", self.js)

    def test_responsive_bloque2(self):
        self.assertIn(".toast-action", self.css)
        self.assertIn(".cmp-list", self.css)
        self.assertIn("@media (max-width: 760px)", self.css)


if __name__ == "__main__":
    unittest.main()
