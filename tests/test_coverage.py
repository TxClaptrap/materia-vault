# SPDX-License-Identifier: MIT
"""Pruebas del informe de cobertura y de la fiabilidad del catalogo."""

from __future__ import annotations

import unittest

from tests.helpers import DbTestCase

from app import catalog, collection, coverage, db


class TestCoverage(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()

    def test_totales_y_desglose_por_set(self):
        cov = coverage.build_coverage(self.conn)
        self.assertGreater(cov["totals"]["printings"], 0)
        self.assertGreater(cov["totals"]["variants"], 0)
        sets = {row["set_code"]: row for row in cov["by_set"]}
        self.assertIn("fin", sets)
        self.assertIn("tfin", sets)
        self.assertEqual(sets["tfin"]["tokens"], 1)
        self.assertEqual(sets["tfin"]["emblems"], 1)
        self.assertEqual(sets["afin"]["art_cards"], 1)

    def test_desglose_por_idioma(self):
        cov = coverage.build_coverage(self.conn)
        langs = {row["language"]: row for row in cov["by_language"]}
        self.assertIn("en", langs)
        self.assertIn("ja", langs)
        self.assertGreater(langs["ja"]["printings"], 0)

    def test_impresiones_por_idioma_suman_el_total(self):
        """Regresion: el join con variantes multiplicaba las impresiones."""
        cov = coverage.build_coverage(self.conn)
        total_printings = cov["totals"]["printings"]
        total_variants = cov["totals"]["variants"]
        self.assertEqual(
            sum(row["printings"] for row in cov["by_language"]), total_printings
        )
        self.assertEqual(
            sum(row["variants"] for row in cov["by_language"]), total_variants
        )
        for row in cov["by_language"]:
            self.assertLessEqual(row["printings"], row["variants"])
        # No todas las filas pueden tener printings == variants (el bug original).
        self.assertTrue(
            any(row["printings"] != row["variants"] for row in cov["by_language"])
        )

    def test_variantes_por_set_suman_el_total(self):
        cov = coverage.build_coverage(self.conn)
        self.assertEqual(
            sum(row["variants"] for row in cov["by_set"]), cov["totals"]["variants"]
        )
        self.assertEqual(
            sum(row["printings"] for row in cov["by_set"]), cov["totals"]["printings"]
        )

    def test_origen_de_inclusion(self):
        cov = coverage.build_coverage(self.conn)
        sources = {row["source"]: row["printings"] for row in cov["by_source"]}
        self.assertGreater(sources.get("set", 0), 0)
        self.assertGreater(sources.get("promo_types", 0), 0)

    def test_no_es_fiable_si_faltan_sets_por_sincronizar(self):
        cov = coverage.build_coverage(self.conn)
        self.assertFalse(cov["reliable"])
        self.assertTrue(any("sin sincronizar" in r for r in cov["unreliable_reasons"]))

    def test_no_es_fiable_con_candidatas_pendientes(self):
        self._mark_all_synced()
        self._mark_audit_clean()
        cov = coverage.build_coverage(self.conn)
        self.assertTrue(cov["reliable"], cov["unreliable_reasons"])

        self.conn.execute(
            """INSERT INTO catalog_candidate
                   (scryfall_id, set_code, name, reason, source, status, created_at, updated_at)
               VALUES ('x-1','sld','Dudosa','prueba','test','pending','2026-01-01','2026-01-01')"""
        )
        cov = coverage.build_coverage(self.conn)
        self.assertFalse(cov["reliable"])
        self.assertTrue(any("candidata" in r for r in cov["unreliable_reasons"]))

    def test_no_es_fiable_con_errores_de_red(self):
        self._mark_all_synced()
        db.log_start(self.conn, "catalog", "con error")
        log_id = self.conn.execute("SELECT MAX(id) AS id FROM sync_log").fetchone()["id"]
        db.log_finish(
            self.conn, log_id, "partial", "fallo", {"errors": ["set fin: timeout"]}
        )
        cov = coverage.build_coverage(self.conn)
        self.assertFalse(cov["reliable"])
        self.assertIn("set fin: timeout", cov["last_sync"]["errors"])

    def test_no_es_fiable_con_ids_del_csv_sin_resolver(self):
        self._mark_all_synced()
        self.conn.execute(
            """INSERT INTO printings (scryfall_id, name, set_code, is_stub, lang,
                                      source, created_at, updated_at)
               VALUES ('fantasma-1','Carta fantasma','fin',1,'en','manabox_stub',
                       '2026-01-01','2026-01-01')"""
        )
        self.conn.execute(
            """INSERT INTO variants (scryfall_id, finish, language, created_at)
               VALUES ('fantasma-1','nonfoil','en','2026-01-01')"""
        )
        variant_id = self.conn.execute(
            "SELECT id FROM variants WHERE scryfall_id='fantasma-1'"
        ).fetchone()["id"]
        self.conn.execute(
            """INSERT INTO collection_items (variant_id, quantity, condition, source,
                                             created_at, updated_at)
               VALUES (?,1,'near_mint','test','2026-01-01','2026-01-01')""",
            (variant_id,),
        )
        cov = coverage.build_coverage(self.conn)
        self.assertFalse(cov["reliable"])
        self.assertGreaterEqual(cov["collection"]["unresolved"], 1)

    def test_resolucion_de_los_ids_de_la_coleccion(self):
        cov = coverage.build_coverage(self.conn)
        resolution = cov["collection"]
        self.assertEqual(resolution["total_ids"], 7)  # 7 impresiones distintas
        self.assertEqual(resolution["unresolved"], 0)
        self.assertGreater(resolution["in_catalog"], 0)

    def test_informe_markdown(self):
        text = coverage.render_markdown(coverage.build_coverage(self.conn))
        self.assertIn("# Informe de cobertura", text)
        self.assertIn("## Por set", text)
        self.assertIn("## Por idioma", text)
        self.assertIn("## Origen de inclusión", text)
        self.assertIn("## Candidatas a curar", text)
        self.assertIn("NO FIABLE", text)

    def test_write_report_escribe_el_fichero(self):
        from pathlib import Path

        target = Path(self._tmp.name) / "docs" / "coverage.md"
        path = coverage.write_report(self.conn, target)
        self.assertTrue(Path(path).exists())
        self.assertIn("Informe de cobertura", Path(path).read_text(encoding="utf-8"))

    def test_summary_usa_la_fiabilidad_de_coverage(self):
        summary = collection.summary(self.conn)
        self.assertFalse(summary["catalog"]["complete"])
        self.assertTrue(summary["catalog"]["unreliable_reasons"])
        self.assertIn("candidates_pending", summary["catalog"])
        self.assertIn("generic_sets", summary["catalog"])
        for item in summary["catalog"]["generic_sets"]:
            self.assertEqual(item["kind"], "generic")

    # -- helpers -----------------------------------------------------------
    def _mark_audit_clean(self) -> None:
        """Simula una auditoria all_cards reciente y sin diferencias."""
        for key, value in {
            "bulk_audit_at": "2026-01-01T00:00:00+00:00",
            "bulk_audit_type": "all_cards",
            "bulk_audit_expected": "6000",
            "bulk_audit_pending_ids": "0",
            "bulk_audit_pending_variants": "0",
            "bulk_audit_bulk_updated_at": "2026-01-01T00:00:00+00:00",
            "bulk_audit_sha256": "deadbeef",
        }.items():
            db.set_meta(self.conn, key, value)

    def _mark_all_synced(self) -> None:
        for row in self.conn.execute(
            "SELECT set_code FROM catalog_inclusion WHERE scope='set' AND status='included'"
        ).fetchall():
            self.conn.execute(
                """INSERT INTO sets (code, name, synced_at) VALUES (?, ?, '2026-01-01T00:00:00+00:00')
                   ON CONFLICT(code) DO UPDATE SET synced_at='2026-01-01T00:00:00+00:00'""",
                (row["set_code"], row["set_code"].upper()),
            )


if __name__ == "__main__":
    unittest.main()
