# SPDX-License-Identifier: MIT
"""Pruebas del reset de coleccion (solo collection_items)."""

from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path

from tests.helpers import DbTestCase

from app import artcards, collection_ops, groups, lists
from app.server import Api

CID = "11111111-1111-4111-8111-111111111111"
CID_JA = "11111111-1111-4111-8111-111111111112"


def variant_id(conn, sid, finish, language="en"):
    row = conn.execute(
        "SELECT id FROM variants WHERE scryfall_id=? AND finish=? AND language=?",
        (sid, finish, language),
    ).fetchone()
    return int(row["id"]) if row else None


def snapshot(conn) -> dict:
    return {
        "items": conn.execute("SELECT COUNT(*) AS n FROM collection_items").fetchone()["n"],
        "units": conn.execute(
            "SELECT COALESCE(SUM(quantity),0) AS n FROM collection_items"
        ).fetchone()["n"],
        "lists": conn.execute("SELECT COUNT(*) AS n FROM custom_lists").fetchone()["n"],
        "list_items": conn.execute("SELECT COUNT(*) AS n FROM custom_list_items").fetchone()["n"],
        "artcards": conn.execute("SELECT COUNT(*) AS n FROM artcard_review").fetchone()["n"],
        "art_owned": conn.execute(
            "SELECT COUNT(*) AS n FROM artcard_review WHERE owned=1"
        ).fetchone()["n"],
        "ignored": conn.execute("SELECT COUNT(*) AS n FROM ignored_groups").fetchone()["n"],
        "printings": conn.execute("SELECT COUNT(*) AS n FROM printings").fetchone()["n"],
    }


class ResetTestCase(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()
        # Lista con un elemento
        target = lists.create_list(self.conn, "Vender")
        lists.add_item(self.conn, target["id"], variant_id(self.conn, CID, "nonfoil"), 2)
        # Arte marcada como owned
        art = artcards.list_artcards(self.conn)[0]
        artcards.update_artcard(self.conn, art["id"], owned=True)
        # Ignorada por grupo + acabado
        self.gk = groups.group_key(self.conn, variant_id(self.conn, CID, "foil"))
        groups.ignore_group(self.conn, self.gk, "foil", "no me interesa")
        self.api = Api(db_path=Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]))

    def call(self, body):
        return self.api.handle("POST", "/api/collection/reset", {}, body)


class TestResetFrase(ResetTestCase):
    def test_frase_incorrecta_no_cambia_nada(self):
        before = snapshot(self.conn)
        status, payload, _ = self.call({"confirm": "reset"})
        self.assertEqual(status, 400)
        self.assertIn("RESET", payload["error"])
        self.assertEqual(snapshot(self.conn), before)

    def test_sin_frase_no_cambia_nada(self):
        before = snapshot(self.conn)
        status, _, _ = self.call({})
        self.assertEqual(status, 400)
        self.assertEqual(snapshot(self.conn), before)


class TestResetCorrecto(ResetTestCase):
    def test_vacia_solo_la_coleccion(self):
        before = snapshot(self.conn)
        status, res, _ = self.call({"confirm": "RESET"})
        self.assertEqual(status, 200)
        self.assertEqual(res["deleted_items"], before["items"])
        self.assertEqual(res["deleted_units"], before["units"])

        after = snapshot(self.conn)
        self.assertEqual(after["items"], 0)
        self.assertEqual(after["units"], 0)
        # Se conserva todo lo demas.
        self.assertEqual(after["lists"], before["lists"])
        self.assertEqual(after["list_items"], before["list_items"])
        self.assertEqual(after["artcards"], before["artcards"])
        self.assertEqual(after["art_owned"], before["art_owned"])
        self.assertEqual(after["ignored"], before["ignored"])
        self.assertEqual(after["printings"], before["printings"])

    def test_backup_valido_y_restaurable(self):
        before = snapshot(self.conn)
        status, res, _ = self.call({"confirm": "RESET"})
        self.assertEqual(status, 200)
        self.assertIsNotNone(res["backup"])
        copia = sqlite3.connect(res["backup"])
        try:
            items = copia.execute("SELECT COUNT(*) FROM collection_items").fetchone()[0]
            units = copia.execute("SELECT SUM(quantity) FROM collection_items").fetchone()[0]
            integridad = copia.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            copia.close()
        self.assertEqual(items, before["items"])
        self.assertEqual(units, before["units"])
        self.assertEqual(integridad, "ok")

    def test_faltantes_reaparecen_salvo_ignoradas(self):
        status, _, _ = self.call({"confirm": "RESET"})
        self.assertEqual(status, 200)
        data = groups.missing_groups(self.conn, per_page=1000)
        row = [i for i in data["items"] if i["group_key"] == self.gk]
        self.assertEqual(len(row), 1)
        missing = {f["finish"] for f in row[0]["finishes"] if f["missing"]}
        self.assertIn("nonfoil", missing)
        self.assertNotIn("foil", missing)  # sigue ignorada

    def test_resumen_queda_a_cero(self):
        self.call({"confirm": "RESET"})
        from app import collection

        summary = collection.summary(self.conn)
        self.assertEqual(summary["collection"]["units"], 0)
        self.assertEqual(summary["collection"]["items"], 0)
        self.assertEqual(summary["value"]["total"], 0)


class TestResetUi(unittest.TestCase):
    def setUp(self):
        from tests.helpers import ROOT

        self.html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")

    def test_boton_rojo_visible(self):
        self.assertIn('id="collection-reset-btn"', self.html)
        self.assertIn("btn-danger", self.html)
        self.assertIn("Resetear colección", self.html)

    def test_zona_de_confirmacion(self):
        self.assertIn('id="collection-reset-panel"', self.html)
        self.assertIn('id="collection-reset-input"', self.html)
        self.assertIn('id="collection-reset-confirm"', self.html)
        self.assertIn("Escribe RESET", self.html)
        self.assertIn("Se conservan listas, artes,", self.html)
        self.assertIn("ignoradas y catálogo", self.html)

    def test_boton_deshabilitado_hasta_reset(self):
        self.assertIn('id="collection-reset-confirm" disabled', self.html)
        self.assertIn('e.target.value.trim() !== "RESET"', self.js)

    def test_envia_la_frase_exacta(self):
        self.assertIn('confirm: "RESET"', self.js)
        self.assertIn("/api/collection/reset", self.js)

    def test_refresca_sin_recargar(self):
        self.assertIn("loadSummary();", self.js)
        self.assertIn("loadCollection();", self.js)
        self.assertIn("loadMissing();", self.js)
        # El reset refresca en caliente (no recarga la pagina). El unico reload
        # del JS es el de reiniciar el servidor desde Avanzado.
        start = self.js.index('document.getElementById("collection-reset-confirm").addEventListener("click"')
        end = self.js.index("\n});", start)
        block = self.js[start:end]
        self.assertNotIn("location.reload", block)
        self.assertIn("loadLists();", block)
        self.assertEqual(self.js.count("location.reload"), 1)
        self.assertIn("async function restartServer()", self.js)


if __name__ == "__main__":
    unittest.main()
