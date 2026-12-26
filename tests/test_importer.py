# SPDX-License-Identifier: MIT
"""Pruebas de importacion del CSV de ManaBox (sin perder campos)."""

from __future__ import annotations

import json
import unittest

from tests.helpers import DbTestCase, FIXTURES

from app import importer


class TestImportCsv(DbTestCase):
    def test_importa_todas_las_filas_y_unidades(self):
        stats = self.import_fixture()
        self.assertEqual(stats["rows"], 8)
        # 1 + 1 + 3 + 1 + 1 + 1 + 1 + 2 = 11
        self.assertEqual(stats["units"], 11)
        self.assertEqual(stats["skipped"], 0)

    def test_no_pierde_ningun_campo_del_csv(self):
        self.import_fixture()
        row = self.conn.execute(
            "SELECT raw_json FROM collection_items WHERE manabox_id = '105647'"
        ).fetchone()
        raw = json.loads(row["raw_json"])
        self.assertEqual(set(raw.keys()), set(importer.EXPECTED_COLUMNS))
        self.assertEqual(raw["Name"], "Cid, Timeless Artificer")
        self.assertEqual(raw["Purchase price"], "7.27")
        self.assertEqual(raw["Added"], "2025-07-07T13:40:46.624Z")

    def test_normal_se_guarda_como_nonfoil(self):
        self.import_fixture()
        row = self.conn.execute(
            """SELECT v.finish, v.language FROM collection_items ci
               JOIN variants v ON v.id = ci.variant_id
               WHERE ci.manabox_id = '105647'"""
        ).fetchone()
        self.assertEqual(row["finish"], "nonfoil")
        self.assertEqual(row["language"], "en")

    def test_cantidad_se_guarda_en_la_fila_no_en_la_variante(self):
        self.import_fixture()
        row = self.conn.execute(
            "SELECT quantity FROM collection_items WHERE manabox_id = '105766'"
        ).fetchone()
        self.assertEqual(row["quantity"], 3)

    def test_reimportar_es_idempotente(self):
        first = self.import_fixture()
        second = self.import_fixture()
        self.assertEqual(first["rows"], second["rows"])
        self.assertEqual(second["created"], 0)
        self.assertEqual(second["updated"], 8)
        total = self.conn.execute(
            "SELECT COUNT(*) AS n, SUM(quantity) AS u FROM collection_items"
        ).fetchone()
        self.assertEqual(total["n"], 8)
        self.assertEqual(total["u"], 11)

    def test_normal_y_foil_con_el_mismo_manabox_id_son_filas_distintas(self):
        """ManaBox ID identifica la impresion, no la fila: no debe colapsarlas."""
        self.import_fixture()
        rows = self.conn.execute(
            """SELECT v.finish, ci.quantity, ci.import_key
               FROM collection_items ci JOIN variants v ON v.id = ci.variant_id
               WHERE ci.manabox_id = '105647' ORDER BY v.finish"""
        ).fetchall()
        self.assertEqual([r["finish"] for r in rows], ["foil", "nonfoil"])
        self.assertEqual(len({r["import_key"] for r in rows}), 2)

    def test_crea_impresion_provisional_si_falta_en_catalogo(self):
        # Sin cargar catalogo, el import debe crear stubs y no fallar.
        stats = self.import_fixture()
        # 7 impresiones distintas (Cid normal y foil comparten Scryfall ID)
        self.assertEqual(stats["stubs"], 7)
        stubs = self.conn.execute(
            "SELECT COUNT(*) AS n FROM printings WHERE is_stub = 1"
        ).fetchone()["n"]
        self.assertEqual(stubs, 7)

    def test_el_catalogo_real_sustituye_al_stub(self):
        self.import_fixture()
        self.load_catalog()
        row = self.conn.execute(
            "SELECT is_stub, name FROM printings WHERE scryfall_id = ?",
            ("11111111-1111-4111-8111-111111111111",),
        ).fetchone()
        self.assertEqual(row["is_stub"], 0)
        self.assertEqual(row["name"], "Cid, Timeless Artificer")

    def test_carta_de_set_pendiente_se_incluye_por_carta(self):
        self.prepare()
        row = self.conn.execute(
            """SELECT status, source FROM catalog_inclusion
               WHERE scope='card' AND scryfall_id = ?""",
            ("55555555-5555-4555-8555-555555555551",),
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["status"], "included")

    def test_csv_real_tiene_las_columnas_esperadas(self):
        """Comprueba el CSV original si esta disponible (solo lectura)."""
        from app.server import DEFAULT_CSV

        if not DEFAULT_CSV.exists():
            self.skipTest("CSV original no disponible")
        rows = importer.read_csv(DEFAULT_CSV)
        self.assertEqual(len(rows), 1776)
        self.assertEqual(set(rows[0].keys()), set(importer.EXPECTED_COLUMNS))
        self.assertEqual(sum(int(r["Quantity"]) for r in rows), 1931)
        self.assertEqual(len({r["Scryfall ID"] for r in rows}), 1195)


if __name__ == "__main__":
    unittest.main()
