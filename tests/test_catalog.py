# SPDX-License-Identifier: MIT
"""Pruebas de clasificacion e inclusion en el catalogo."""

from __future__ import annotations

import unittest

from tests.helpers import DbTestCase, FakeScryfall, load_fixture_cards

from app import catalog


def card(**kwargs) -> dict:
    base = {
        "id": "99999999-9999-4999-8999-999999999999",
        "name": "Test",
        "set": "sld",
        "set_name": "Secret Lair Drop",
        "set_type": "box",
        "collector_number": "1",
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


class TestClassify(DbTestCase):
    def test_set_incluido(self):
        status, reason, source = catalog.classify(card(set="fin"), {"fin"}, set())
        self.assertEqual(status, "included")
        self.assertIn("fin", reason)

    def test_sld_con_promo_types_ff_entra(self):
        status, reason, source = catalog.classify(
            card(promo_types=["ffx", "universesbeyond"]), set(), {"sld"}
        )
        self.assertEqual(status, "included")
        self.assertEqual(source, "scryfall:promo_types")
        self.assertIn("ffx", reason)

    def test_sld_sin_marca_ff_queda_pendiente(self):
        status, _, _ = catalog.classify(
            card(promo_types=["universesbeyond"]), set(), {"sld"}
        )
        self.assertEqual(status, "pending")

    def test_set_generico_no_vigilado_sin_ff_queda_excluido(self):
        status, _, _ = catalog.classify(card(set="mkm"), set(), set())
        self.assertEqual(status, "excluded")

    def test_prefijo_ff_demasiado_corto_no_cuenta(self):
        self.assertEqual(catalog.ff_promo_types({"promo_types": ["ff"]}), [])
        self.assertEqual(catalog.ff_promo_types({"promo_types": ["ffvii"]}), ["ffvii"])

    def test_fca_no_es_art_card(self):
        fca = card(set="fca", set_type="masterpiece", layout="normal")
        self.assertFalse(catalog.is_art_card(fca))

    def test_afin_y_afic_son_art_cards(self):
        self.assertTrue(catalog.is_art_card(card(set="afin", set_type="memorabilia", layout="art_series")))
        self.assertTrue(catalog.is_art_card(card(set="afic", set_type="memorabilia", layout="art_series")))

    def test_token_y_emblema_no_son_art_cards(self):
        self.assertFalse(catalog.is_art_card(card(set="tfin", set_type="token", layout="token")))
        self.assertFalse(catalog.is_art_card(card(set="tfin", set_type="token", layout="emblem")))


class TestUpsert(DbTestCase):
    def test_crea_variantes_por_acabado(self):
        self.load_catalog()
        rows = self.conn.execute(
            "SELECT finish FROM variants WHERE scryfall_id=? ORDER BY finish",
            ("11111111-1111-4111-8111-111111111111",),
        ).fetchall()
        self.assertEqual([r["finish"] for r in rows], ["foil", "nonfoil"])

    def test_no_duplica_variantes_al_repetir(self):
        self.load_catalog()
        self.load_catalog()
        count = self.conn.execute(
            "SELECT COUNT(*) AS n FROM variants WHERE scryfall_id=?",
            ("11111111-1111-4111-8111-111111111111",),
        ).fetchone()["n"]
        self.assertEqual(count, 2)

    def test_marca_tokens_y_emblemas(self):
        self.load_catalog()
        token = self.conn.execute(
            "SELECT is_token, is_emblem FROM printings WHERE scryfall_id=?",
            ("33333333-3333-4333-8333-333333333331",),
        ).fetchone()
        self.assertEqual((token["is_token"], token["is_emblem"]), (1, 0))
        emblem = self.conn.execute(
            "SELECT is_token, is_emblem FROM printings WHERE scryfall_id=?",
            ("33333333-3333-4333-8333-333333333332",),
        ).fetchone()
        self.assertEqual((emblem["is_token"], emblem["is_emblem"]), (0, 1))

    def test_imagenes_de_cara_doble(self):
        self.load_catalog()
        row = self.conn.execute(
            "SELECT image_small FROM printings WHERE scryfall_id=?",
            ("22222222-2222-4222-8222-222222222221",),
        ).fetchone()
        self.assertIn("terra-245", row["image_small"])

    def test_sync_catalog_con_cliente_falso(self):
        client = FakeScryfall()
        stats = catalog.sync_catalog(
            self.conn,
            client,
            set_codes=["fin", "tfin"],
            include_groups=False,
            include_watched=False,
        )
        self.assertEqual(stats["sets"], 2)
        self.assertGreater(stats["cards"], 0)
        self.assertEqual(stats["errors"], [])
        self.assertGreater(stats["tokens"], 0)
        self.assertGreater(stats["emblems"], 0)

    def test_sync_descubre_cartas_ff_en_sets_genericos(self):
        client = FakeScryfall()
        stats = catalog.sync_catalog(
            self.conn,
            client,
            set_codes=None,
            include_groups=False,
            include_watched=True,
        )
        self.assertGreaterEqual(stats["included_by_promo"], 2)  # SLD 1858 + PMEI
        row = self.conn.execute(
            "SELECT reason FROM catalog_inclusion WHERE scryfall_id=?",
            ("55555555-5555-4555-8555-555555555551",),
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertIn("promo_types", row["reason"])

    def test_sync_respeta_limite_por_set(self):
        client = FakeScryfall()
        catalog.sync_catalog(
            self.conn, client, set_codes=["fin"], limit_per_set=1,
            include_groups=False, include_watched=False,
        )
        count = self.conn.execute(
            "SELECT COUNT(*) AS n FROM printings WHERE set_code='fin'"
        ).fetchone()["n"]
        self.assertEqual(count, 1)

    def test_semilla_no_pisa_decision_del_usuario(self):
        catalog.seed_inclusion(self.conn)
        self.conn.execute(
            "UPDATE catalog_inclusion SET status='excluded', auto=0 WHERE set_code='sld'"
        )
        catalog.seed_inclusion(self.conn)
        row = self.conn.execute(
            "SELECT status, auto FROM catalog_inclusion WHERE set_code='sld'"
        ).fetchone()
        self.assertEqual(row["status"], "excluded")
        self.assertEqual(row["auto"], 0)

    def test_upsert_set_no_marca_el_set_como_sincronizado(self):
        catalog.upsert_set(self.conn, {"code": "fin", "name": "Final Fantasy"})
        row = self.conn.execute("SELECT synced_at FROM sets WHERE code='fin'").fetchone()
        self.assertIsNone(row["synced_at"])

    def test_catalogo_incompleto_hasta_sincronizar_los_sets_incluidos(self):
        from app import collection

        self.load_catalog()
        summary = collection.summary(self.conn)
        self.assertFalse(summary["catalog"]["complete"])
        self.assertEqual(summary["catalog"]["synced_sets"], 0)

    def test_sync_registra_el_resultado_en_el_log(self):
        client = FakeScryfall()
        catalog.sync_catalog(
            self.conn, client, set_codes=["tfin"],
            include_groups=False, include_watched=False,
        )
        row = self.conn.execute(
            "SELECT status, message FROM sync_log WHERE kind='catalog' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["status"], "ok")
        self.assertIn("cartas", row["message"])

    def test_resuelve_los_stubs_de_la_coleccion(self):
        self.import_fixture()  # sin catalogo: todo provisional
        client = FakeScryfall()
        result = catalog.resolve_collection_stubs(self.conn, client)
        self.assertEqual(result["stubs"], 7)
        self.assertEqual(result["resolved"], 7)
        self.assertEqual(result["missing"], [])
        stubs = self.conn.execute(
            """SELECT COUNT(*) AS n FROM printings p WHERE p.is_stub=1
               AND p.scryfall_id IN (SELECT v.scryfall_id FROM variants v
                                     JOIN collection_items ci ON ci.variant_id=v.id)"""
        ).fetchone()["n"]
        self.assertEqual(stubs, 0)

    def test_resolver_stub_lo_incluye_en_el_catalogo(self):
        self.import_fixture()
        catalog.resolve_collection_stubs(self.conn, FakeScryfall())
        # Day of Judgment SLD 1858 no lleva promo_types ff en el fixture? si los lleva,
        # pero la clave es que quede resuelto e incluido por pertenencia.
        row = self.conn.execute(
            "SELECT status, source FROM catalog_inclusion WHERE scryfall_id=?",
            ("55555555-5555-4555-8555-555555555551",),
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["status"], "included")
        self.assertEqual(row["source"], "manabox_csv")

    def test_stub_inexistente_se_reporta_sin_romper(self):
        self.import_fixture()

        class ClienteSinCarta(FakeScryfall):
            def card(self, scryfall_id):
                raise KeyError(scryfall_id)

        result = catalog.resolve_collection_stubs(self.conn, ClienteSinCarta())
        self.assertEqual(result["resolved"], 0)
        self.assertEqual(len(result["missing"]), 7)

    def test_exclusion_manual_saca_del_catalogo(self):
        self.load_catalog()
        before = self.conn.execute(
            "SELECT COUNT(*) AS n FROM printings WHERE set_code='tfin' AND is_stub=0"
        ).fetchone()["n"]
        self.assertGreater(before, 0)
        self.conn.execute(
            "UPDATE catalog_inclusion SET status='excluded' WHERE scope='set' AND set_code='tfin'"
        )
        from app import collection

        data = collection.missing_page(self.conn, per_page=500)
        self.assertNotIn("tfin", {i["set_code"] for i in data["items"]})


if __name__ == "__main__":
    unittest.main()
