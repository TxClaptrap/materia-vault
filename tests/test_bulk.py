# SPDX-License-Identifier: MIT
"""Pruebas del escaneo del bulk default_cards (sin red: JSONL de fixture)."""

from __future__ import annotations

import gzip
import json
import unittest
from pathlib import Path

from tests.helpers import DbTestCase

from app import bulk, catalog


def card(**kwargs) -> dict:
    base = {
        "id": "ffffffff-0000-4000-8000-000000000001",
        "name": "Unknown Card",
        "set": "unk",
        "set_name": "Unknown Promos",
        "set_type": "promo",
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


class TestBulkScan(DbTestCase):
    def setUp(self):
        super().setUp()
        self.load_catalog()
        self.gz = Path(self._tmp.name) / "default_cards.jsonl.gz"
        cards = [
            # FF por promo_types en un set que no vigilamos
            card(
                id="ffffffff-0000-4000-8000-00000000000a",
                name="Some Promo",
                set="unk",
                collector_number="10",
                promo_types=["ffvii", "universesbeyond"],
            ),
            # FF por flavor_name conocido
            card(
                id="ffffffff-0000-4000-8000-00000000000b",
                name="Colossus Hammer",
                set="unk",
                collector_number="11",
                flavor_name="Gaia's Dark Hammer",
            ),
            # Solo coincide por nombre: candidata
            card(
                id="ffffffff-0000-4000-8000-00000000000c",
                name="Cid, Timeless Artificer",
                set="unk",
                collector_number="12",
            ),
            # Digital: se ignora
            card(
                id="ffffffff-0000-4000-8000-00000000000d",
                name="Digital Only",
                set="unk",
                collector_number="13",
                digital=True,
                games=["arena"],
                promo_types=["ffvii"],
            ),
            # Ajena del todo
            card(
                id="ffffffff-0000-4000-8000-00000000000e",
                name="Grizzly Bears",
                set="unk",
                collector_number="14",
            ),
        ]
        with gzip.open(self.gz, "wt", encoding="utf-8") as fh:
            for item in cards:
                fh.write(json.dumps(item) + "\n")

    def test_scan_clasifica_hallazgos(self):
        stats = bulk.scan(self.conn, path=self.gz)
        self.assertEqual(stats["lines"], 5)
        self.assertEqual(stats["paper"], 4)  # la digital se descarta
        self.assertEqual(stats["promo_hits"], 1)
        self.assertEqual(stats["flavor_hits"], 1)
        self.assertEqual(stats["name_hits"], 1)
        self.assertEqual(stats["findings"], 3)
        self.assertTrue(Path(stats["findings_file"]).exists())

    def test_scan_no_cuenta_lo_ya_conocido(self):
        # Colossus Hammer 1866 en ya esta en el catalogo (mismo id no, pero el nombre si)
        stats = bulk.scan(self.conn, path=self.gz)
        self.assertGreaterEqual(stats["new_promo"], 1)

    def test_apply_incluye_los_fuertes_y_ignora_el_ruido_de_nombres(self):
        bulk.scan(self.conn, path=self.gz)
        stats = bulk.apply_findings(self.conn, client=None)
        self.assertEqual(stats["included"], 2)
        self.assertEqual(stats["candidates"], 0)
        self.assertEqual(stats["name_hits_ignored"], 1)

        included = self.conn.execute(
            "SELECT status FROM catalog_inclusion WHERE scryfall_id=?",
            ("ffffffff-0000-4000-8000-00000000000a",),
        ).fetchone()
        self.assertEqual(included["status"], "included")

        # El ruido por nombre no se registra como candidata por defecto.
        candidate = self.conn.execute(
            "SELECT 1 FROM catalog_candidate WHERE scryfall_id=?",
            ("ffffffff-0000-4000-8000-00000000000c",),
        ).fetchone()
        self.assertIsNone(candidate)

    def test_apply_puede_registrar_candidatas_por_nombre_si_se_pide(self):
        bulk.scan(self.conn, path=self.gz)
        stats = bulk.apply_findings(self.conn, client=None, include_name_candidates=True)
        self.assertEqual(stats["candidates"], 1)
        candidate = self.conn.execute(
            "SELECT status FROM catalog_candidate WHERE scryfall_id=?",
            ("ffffffff-0000-4000-8000-00000000000c",),
        ).fetchone()
        self.assertEqual(candidate["status"], "pending")

    def test_apply_ignora_las_digitales(self):
        bulk.scan(self.conn, path=self.gz)
        bulk.apply_findings(self.conn, client=None)
        row = self.conn.execute(
            "SELECT 1 FROM catalog_inclusion WHERE scryfall_id=?",
            ("ffffffff-0000-4000-8000-00000000000d",),
        ).fetchone()
        self.assertIsNone(row)

    def test_scan_sin_fichero_falla_claro(self):
        with self.assertRaises(FileNotFoundError):
            bulk.scan(self.conn, path=Path(self._tmp.name) / "no_existe.gz")


class TestBulkMeta(DbTestCase):
    def test_meta_local_es_none_al_principio(self):
        self.assertIsNone(bulk.local_meta())

    def test_meta_local_lee_el_json(self):
        bulk.bulk_dir().mkdir(parents=True, exist_ok=True)
        bulk.meta_path().write_text(
            json.dumps({"type": "default_cards", "updated_at": "2026-01-01"}), encoding="utf-8"
        )
        meta = bulk.local_meta()
        self.assertEqual(meta["updated_at"], "2026-01-01")


if __name__ == "__main__":
    unittest.main()
