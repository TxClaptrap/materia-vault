# SPDX-License-Identifier: MIT
"""Pruebas de la auditoria completa contra all_cards y de la revision por API."""

from __future__ import annotations

import gzip
import json
import unittest
from pathlib import Path

from tests.helpers import DbTestCase, FakeScryfall

from app import bulk, catalog, coverage, db

ROGRAKH_EN = "05e9d580-5da2-4559-b611-870726c53791"
ROGRAKH_JA = "e11adac1-b0bb-4cca-a4fa-28ba4352d6b0"
TIFA_EN = "6969ef4f-e27b-40fc-9558-c9281deae80c"
OTHER = "ffffffff-0000-4000-8000-0000000000ff"


def card(**kwargs) -> dict:
    base = {
        "id": OTHER,
        "name": "Unknown Card",
        "set": "mkm",
        "set_name": "Murders at Karlov Manor",
        "set_type": "expansion",
        "collector_number": "1",
        "layout": "normal",
        "lang": "en",
        "finishes": ["nonfoil"],
        "promo": False,
        "promo_types": [],
        "digital": False,
        "games": ["paper"],
        "prices": {},
    }
    base.update(kwargs)
    return base


def rograkh(lang: str, sid: str) -> dict:
    return card(
        id=sid,
        name="Rograkh, Son of Rohgahh",
        set="pf25",
        set_name="MagicFest 2025",
        set_type="promo",
        collector_number="11",
        lang=lang,
        finishes=["nonfoil", "foil"],
        promo_types=["ffxvi", "universesbeyond"],
    )


class AuditTestCase(DbTestCase):
    def setUp(self):
        super().setUp()
        self.load_catalog()
        self.gz = Path(self._tmp.name) / "all_cards.jsonl.gz"
        cards = [
            rograkh("en", ROGRAKH_EN),
            rograkh("ja", ROGRAKH_JA),
            card(
                id=TIFA_EN,
                name="Tifa Lockhart",
                set="pf25",
                set_type="promo",
                collector_number="9",
                promo_types=["ffvii", "universesbeyond"],
                finishes=["nonfoil", "foil"],
            ),
            # Carta de un set incluido que ya esta en la BD: no debe duplicarse.
            card(
                id="11111111-1111-4111-8111-111111111111",
                name="Cid, Timeless Artificer",
                set="fin",
                collector_number="216",
                finishes=["nonfoil", "foil"],
            ),
            # Carta ajena: no es FF, no debe entrar.
            card(id=OTHER, name="Grizzly Bears", set="mkm", collector_number="1"),
        ]
        with gzip.open(self.gz, "wt", encoding="utf-8") as fh:
            for item in cards:
                fh.write(json.dumps(item) + "\n")

    def test_auditoria_anade_rograkh_japones(self):
        # La BD solo tiene la inglesa.
        catalog.upsert_printing(self.conn, rograkh("en", ROGRAKH_EN))
        self.assertIsNone(
            self.conn.execute(
                "SELECT 1 FROM printings WHERE scryfall_id=?", (ROGRAKH_JA,)
            ).fetchone()
        )

        result = bulk.audit_catalog(self.conn, path=self.gz)
        self.assertEqual(result["inserted"], 2)  # Rograkh ja + Tifa
        self.assertEqual(result["pending_ids"], 0)
        self.assertEqual(result["pending_variants"], 0)

        row = self.conn.execute(
            "SELECT lang, set_code, collector_number FROM printings WHERE scryfall_id=?",
            (ROGRAKH_JA,),
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["lang"], "ja")
        self.assertEqual(row["set_code"], "pf25")
        self.assertEqual(row["collector_number"], "11")

        finishes = {
            r["finish"]
            for r in self.conn.execute(
                "SELECT finish FROM variants WHERE scryfall_id=?", (ROGRAKH_JA,)
            )
        }
        self.assertEqual(finishes, {"nonfoil", "foil"})

    def test_auditoria_no_duplica_lo_que_ya_esta(self):
        catalog.upsert_printing(self.conn, rograkh("en", ROGRAKH_EN))
        before = self.conn.execute("SELECT COUNT(*) AS n FROM printings").fetchone()["n"]
        bulk.audit_catalog(self.conn, path=self.gz)
        after = self.conn.execute("SELECT COUNT(*) AS n FROM printings").fetchone()["n"]
        self.assertEqual(after - before, 2)  # solo ja + Tifa

    def test_auditoria_ignora_cartas_ajenas(self):
        bulk.audit_catalog(self.conn, path=self.gz)
        self.assertIsNone(
            self.conn.execute(
                "SELECT 1 FROM printings WHERE scryfall_id=?", (OTHER,)
            ).fetchone()
        )

    def test_auditoria_detecta_variantes_que_faltan(self):
        # Carta ya en BD pero sin la variante foil.
        catalog.upsert_printing(
            self.conn, card(id=TIFA_EN, name="Tifa Lockhart", set="pf25",
                            collector_number="9", promo_types=["ffvii"],
                            finishes=["nonfoil"])
        )
        result = bulk.audit_catalog(self.conn, path=self.gz)
        self.assertGreaterEqual(result["variants_added"], 1)
        finishes = {
            r["finish"]
            for r in self.conn.execute(
                "SELECT finish FROM variants WHERE scryfall_id=?", (TIFA_EN,)
            )
        }
        self.assertIn("foil", finishes)

    def test_dry_run_no_inserta(self):
        result = bulk.audit_catalog(self.conn, path=self.gz, apply=False)
        self.assertGreaterEqual(result["missing_ids"], 2)
        self.assertEqual(result["inserted"], 0)
        self.assertGreater(result["pending_ids"], 0)
        self.assertIsNone(
            self.conn.execute(
                "SELECT 1 FROM printings WHERE scryfall_id=?", (ROGRAKH_JA,)
            ).fetchone()
        )

    def test_auditoria_guarda_estado(self):
        bulk.audit_catalog(self.conn, path=self.gz)
        status = bulk.audit_status(self.conn)
        self.assertTrue(status["present"])
        self.assertEqual(status["type"], "all_cards")
        self.assertEqual(status["pending_ids"], 0)
        self.assertGreater(status["expected"], 0)

    def test_auditoria_registra_fuente(self):
        bulk.audit_catalog(self.conn, path=self.gz)
        row = self.conn.execute(
            "SELECT status, source FROM catalog_inclusion WHERE scryfall_id=?",
            (ROGRAKH_JA,),
        ).fetchone()
        self.assertEqual(row["status"], "included")
        self.assertEqual(row["source"], "scryfall:promo_types")


class TestCoverageConAuditoria(AuditTestCase):
    def _mark_all_synced(self):
        for row in self.conn.execute(
            "SELECT set_code FROM catalog_inclusion WHERE scope='set' AND status='included'"
        ).fetchall():
            self.conn.execute(
                """INSERT INTO sets (code, name, synced_at)
                   VALUES (?, ?, '2026-01-01T00:00:00+00:00')
                   ON CONFLICT(code) DO UPDATE SET synced_at='2026-01-01T00:00:00+00:00'""",
                (row["set_code"], row["set_code"].upper()),
            )

    def test_sin_auditoria_no_es_fiable(self):
        self._mark_all_synced()
        cov = coverage.build_coverage(self.conn)
        self.assertFalse(cov["reliable"])
        self.assertTrue(any("all_cards" in r for r in cov["unreliable_reasons"]))

    def test_con_diferencias_pendientes_no_es_fiable(self):
        self._mark_all_synced()
        bulk.audit_catalog(self.conn, path=self.gz, apply=False)
        cov = coverage.build_coverage(self.conn)
        self.assertFalse(cov["reliable"])
        self.assertTrue(
            any("faltan en la BD" in r or "variante" in r for r in cov["unreliable_reasons"]),
            cov["unreliable_reasons"],
        )

    def test_con_auditoria_limpia_es_fiable(self):
        self._mark_all_synced()
        bulk.audit_catalog(self.conn, path=self.gz)
        cov = coverage.build_coverage(self.conn)
        self.assertTrue(cov["reliable"], cov["unreliable_reasons"])
        self.assertEqual(cov["audit"]["pending_ids"], 0)

    def test_sets_genericos_se_presentan_como_tales(self):
        cov = coverage.build_coverage(self.conn)
        self.assertTrue(cov["generic_sets"])
        for item in cov["generic_sets"]:
            self.assertEqual(item["kind"], "generic")
            self.assertIn("por carta", item["note"])
        # No se presentan como sets FF completos.
        self.assertNotIn("pmei", cov["included_sets"])


class TestReviewSetsApi(DbTestCase):
    def test_revision_anade_la_japonesa_que_falta(self):
        self.load_catalog()
        catalog.upsert_printing(self.conn, rograkh("en", ROGRAKH_EN))
        client = FakeScryfall([rograkh("en", ROGRAKH_EN), rograkh("ja", ROGRAKH_JA)])
        result = catalog.review_sets_via_api(self.conn, client, set_codes=("pf25",))
        self.assertEqual(result["inserted"], 1)
        row = self.conn.execute(
            "SELECT lang FROM printings WHERE scryfall_id=?", (ROGRAKH_JA,)
        ).fetchone()
        self.assertEqual(row["lang"], "ja")
        self.assertEqual(
            {r["finish"] for r in self.conn.execute(
                "SELECT finish FROM variants WHERE scryfall_id=?", (ROGRAKH_JA,)
            )},
            {"nonfoil", "foil"},
        )

    def test_revision_no_anade_ajenas(self):
        self.load_catalog()
        client = FakeScryfall([card(id=OTHER, name="Grizzly Bears", set="pf25", collector_number="1")])
        result = catalog.review_sets_via_api(self.conn, client, set_codes=("pf25",))
        self.assertEqual(result["inserted"], 0)
        self.assertIsNone(
            self.conn.execute("SELECT 1 FROM printings WHERE scryfall_id=?", (OTHER,)).fetchone()
        )

    def test_revision_anade_acabados_que_faltan(self):
        self.load_catalog()
        catalog.upsert_printing(
            self.conn, card(id=TIFA_EN, name="Tifa Lockhart", set="pf25",
                            collector_number="9", promo_types=["ffvii"],
                            finishes=["nonfoil"])
        )
        client = FakeScryfall([
            card(id=TIFA_EN, name="Tifa Lockhart", set="pf25", collector_number="9",
                 promo_types=["ffvii"], finishes=["nonfoil", "foil"])
        ])
        result = catalog.review_sets_via_api(self.conn, client, set_codes=("pf25",))
        self.assertEqual(result["variants_added"], 1)


if __name__ == "__main__":
    unittest.main()
