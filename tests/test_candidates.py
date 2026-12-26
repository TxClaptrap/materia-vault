# SPDX-License-Identifier: MIT
"""Pruebas de la lista de candidatas a curar (sets genericos)."""

from __future__ import annotations

import unittest

from tests.helpers import DbTestCase, FakeScryfall

from app import catalog

FF_ID = "aaaaaaaa-1111-4111-8111-000000000001"
SLD_ID = "bbbbbbbb-2222-4222-8222-000000000002"
SLD_GENERIC = "cccccccc-3333-4333-8333-000000000003"


def card(**kwargs) -> dict:
    base = {
        "id": SLD_ID,
        "name": "Wrath of God",
        "set": "sld",
        "set_name": "Secret Lair Drop",
        "set_type": "box",
        "collector_number": "1900",
        "rarity": "rare",
        "layout": "normal",
        "lang": "en",
        "finishes": ["nonfoil"],
        "promo": False,
        "promo_types": [],
        "digital": False,
        "prices": {},
    }
    base.update(kwargs)
    return base


class TestCandidateHints(DbTestCase):
    def setUp(self):
        super().setUp()
        self.load_catalog()
        # Carta FF con flavor_name: es la senal fuerte para detectar drops.
        catalog.upsert_printing(
            self.conn,
            card(
                id=FF_ID,
                set="fin",
                name="Day of Judgment",
                flavor_name="Spira's Punishment",
                collector_number="1",
            ),
        )

    def test_flavor_name_coincidente_da_candidata(self):
        flavor_terms, name_terms = catalog.build_ff_terms(self.conn)
        hint = catalog.candidate_hint(
            card(flavor_name="Spira's Punishment"), flavor_terms, name_terms
        )
        self.assertIsNotNone(hint)
        self.assertIn("flavor_name", hint[0])
        self.assertEqual(hint[1], "scryfall:flavor_name")

    def test_nombre_coincidente_da_candidata(self):
        flavor_terms, name_terms = catalog.build_ff_terms(self.conn)
        hint = catalog.candidate_hint(
            card(name="Cid, Timeless Artificer"), flavor_terms, name_terms
        )
        self.assertIsNotNone(hint)
        self.assertEqual(hint[1], "scryfall:name_match")

    def test_nombres_genericos_no_dan_candidata(self):
        flavor_terms, name_terms = catalog.build_ff_terms(self.conn)
        for generic in ("Hero", "Bird", "Treasure", "Emblem"):
            self.assertIsNone(
                catalog.candidate_hint(card(name=generic), flavor_terms, name_terms),
                generic,
            )

    def test_tokens_no_se_proponen_por_nombre(self):
        flavor_terms, name_terms = catalog.build_ff_terms(self.conn)
        hint = catalog.candidate_hint(
            card(name="Cid, Timeless Artificer", layout="token", is_token=True),
            flavor_terms,
            name_terms,
        )
        self.assertIsNone(hint)

    def test_normalize_term_quita_tildes_y_puntuacion(self):
        self.assertEqual(catalog.normalize_term("Spira's Punishment"), "spira s punishment")
        self.assertEqual(catalog.normalize_term("Terra // Esper Terra"), "terra")
        self.assertEqual(catalog.normalize_term("K'rrik, Son of Yawgmoth"), "k rrik son of yawgmoth")


class TestCandidateFlow(DbTestCase):
    def test_registrar_candidata_no_la_mete_en_el_catalogo(self):
        before = self.conn.execute("SELECT COUNT(*) AS n FROM printings").fetchone()["n"]
        added = catalog.register_candidate(
            self.conn, card(), "flavor_name coincide", "scryfall:flavor_name"
        )
        self.assertTrue(added)
        after = self.conn.execute("SELECT COUNT(*) AS n FROM printings").fetchone()["n"]
        self.assertEqual(before, after)

    def test_registrar_dos_veces_no_duplica(self):
        catalog.register_candidate(self.conn, card(), "motivo", "test")
        catalog.register_candidate(self.conn, card(), "motivo", "test")
        rows = catalog.list_candidates(self.conn)
        self.assertEqual(len(rows), 1)

    def test_promover_la_incluye_y_marca_estado(self):
        catalog.register_candidate(self.conn, card(), "flavor_name coincide", "test")
        candidate = catalog.list_candidates(self.conn)[0]
        client = FakeScryfall([card()])
        row = catalog.promote_candidate(self.conn, candidate["id"], client=client)
        self.assertIsNotNone(row)
        self.assertIsNotNone(
            self.conn.execute(
                "SELECT 1 FROM printings WHERE scryfall_id = ?", (SLD_ID,)
            ).fetchone()
        )
        inclusion = self.conn.execute(
            "SELECT status, source FROM catalog_inclusion WHERE scryfall_id = ?", (SLD_ID,)
        ).fetchone()
        self.assertEqual(inclusion["status"], "included")
        self.assertEqual(inclusion["source"], "usuario")
        self.assertEqual(catalog.list_candidates(self.conn, status="pending"), [])

    def test_descartar_la_saca_de_pendientes(self):
        catalog.register_candidate(self.conn, card(), "motivo", "test")
        candidate = catalog.list_candidates(self.conn)[0]
        self.assertTrue(catalog.dismiss_candidate(self.conn, candidate["id"]))
        self.assertEqual(catalog.list_candidates(self.conn, status="pending"), [])
        self.assertEqual(len(catalog.list_candidates(self.conn, status="dismissed")), 1)

    def test_sync_genera_candidatas_sin_upsertear_ajenas(self):
        self.load_catalog()
        # Carta FF con flavor_name en el catalogo
        catalog.upsert_printing(
            self.conn,
            card(id=FF_ID, set="fin", name="Day of Judgment", flavor_name="Spira's Punishment"),
        )
        client = FakeScryfall(
            [
                card(id=SLD_ID, flavor_name="Spira's Punishment"),
                card(id=SLD_GENERIC, name="Lightning Bolt", collector_number="1901"),
            ]
        )
        stats = catalog.sync_catalog(
            self.conn,
            client,
            set_codes=None,
            include_groups=False,
            include_watched=True,
            make_backup=False,
        )
        self.assertGreaterEqual(stats["candidates"], 1)
        self.assertIsNone(
            self.conn.execute(
                "SELECT 1 FROM printings WHERE scryfall_id = ?", (SLD_GENERIC,)
            ).fetchone()
        )
        pending = catalog.list_candidates(self.conn)
        self.assertEqual({row["scryfall_id"] for row in pending}, {SLD_ID})


if __name__ == "__main__":
    unittest.main()
