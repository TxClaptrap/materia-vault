# SPDX-License-Identifier: MIT
"""Pruebas de precios Cardmarket EUR, sincronizacion por lotes y auto-update."""

from __future__ import annotations

import unittest

from tests.helpers import DbTestCase, load_fixture_cards

from app import collection, db, prices

CID_EN = "11111111-1111-4111-8111-111111111111"
CID_JA = "11111111-1111-4111-8111-111111111112"
ULTIMA = "77777777-7777-4777-8777-777777777771"


class FakeCollection:
    """Simula POST /cards/collection sin red."""

    def __init__(self, cards: list[dict], fail_batches: tuple[int, ...] = ()):
        self.cards = {c["id"]: c for c in cards}
        self.fail_batches = set(fail_batches)
        self.batches: list[list[str]] = []

    def collection(self, identifiers, batch_size: int = 75):
        index = len(self.batches)
        self.batches.append(list(identifiers))
        if index in self.fail_batches:
            raise RuntimeError("fallo simulado de red")
        data = [self.cards[i] for i in identifiers if i in self.cards]
        not_found = [{"id": i} for i in identifiers if i not in self.cards]
        return {"data": data, "not_found": not_found}


class TestPrices(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()

    def price_of(self, scryfall_id, finish, language="en"):
        row = self.conn.execute(
            """SELECT price_eur FROM variants
               WHERE scryfall_id=? AND finish=? AND language=?""",
            (scryfall_id, finish, language),
        ).fetchone()
        return row["price_eur"] if row else "NO_VARIANTE"

    def test_precio_nonfoil_y_foil_separados(self):
        self.assertEqual(self.price_of(CID_EN, "nonfoil"), 7.27)
        self.assertEqual(self.price_of(CID_EN, "foil"), 9.5)

    def test_precio_etched(self):
        self.assertEqual(self.price_of(ULTIMA, "nonfoil"), 3.5)
        self.assertEqual(self.price_of(ULTIMA, "etched"), 12.0)

    def test_idioma_sin_precio_es_nd(self):
        self.assertIsNone(self.price_of(CID_JA, "nonfoil", "ja"))

    def test_fecha_de_sincronizacion_guardada(self):
        row = self.conn.execute(
            "SELECT price_synced_at, price_source FROM variants WHERE scryfall_id=?",
            (CID_EN,),
        ).fetchone()
        self.assertIsNotNone(row["price_synced_at"])
        self.assertEqual(row["price_source"], "scryfall:cardmarket")

    def test_comparacion_entre_idiomas(self):
        data = collection.price_comparison(self.conn, CID_EN)
        self.assertTrue(data["found"])
        langs = {(r["language"], r["finish"]): r["price_eur"] for r in data["rows"]}
        self.assertEqual(langs[("en", "nonfoil")], 7.27)
        self.assertEqual(langs[("en", "foil")], 9.5)
        self.assertIsNone(langs[("ja", "nonfoil")])
        self.assertTrue(any(r["price_nd"] for r in data["rows"]))

    def test_valor_total_ignora_nd(self):
        summary = collection.summary(self.conn)
        # 7.27 + 9.50 + 3*2.74 + 3.10 + 92.06 + 2*3.30 = 126.75
        self.assertAlmostEqual(summary["value"]["total"], 126.75, places=2)
        self.assertGreater(summary["value"]["nd_units"], 0)

    def test_refresh_desde_cache_no_necesita_red(self):
        self.conn.execute("UPDATE variants SET price_eur = NULL")
        stats = prices.refresh_from_cache(self.conn)
        self.assertGreater(stats["printings"], 0)
        self.assertEqual(self.price_of(CID_EN, "nonfoil"), 7.27)


class TestBatchSync(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()
        self.cards = load_fixture_cards()

    def test_sincroniza_por_lotes_con_collection(self):
        self.conn.execute("UPDATE variants SET price_eur = NULL")
        client = FakeCollection(self.cards)
        stats = prices.sync_prices(self.conn, client)
        self.assertEqual(stats["batches"], 1)
        self.assertGreater(stats["cards"], 0)
        self.assertEqual(stats["errors"], [])
        self.assertEqual(self.conn.execute(
            "SELECT price_eur FROM variants WHERE scryfall_id=? AND finish='nonfoil'", (CID_EN,)
        ).fetchone()["price_eur"], 7.27)

    def test_lotes_de_como_maximo_75(self):
        ids = [r["scryfall_id"] for r in self.conn.execute("SELECT scryfall_id FROM printings")]
        # Duplicamos para pasar de 75 IDs.
        extra = [
            {"id": f"00000000-0000-4000-8000-{i:012d}", "prices": {}}
            for i in range(100)
        ]
        for item in extra:
            self.conn.execute(
                """INSERT INTO printings (scryfall_id, name, set_code, lang, is_stub,
                                          source, created_at, updated_at)
                   VALUES (?, 'Relleno', 'fin', 'en', 0, 'test', '2026-01-01', '2026-01-01')""",
                (item["id"],),
            )
        client = FakeCollection(self.cards)
        stats = prices.sync_prices(self.conn, client)
        self.assertGreaterEqual(stats["batches"], 2)
        for batch in client.batches:
            self.assertLessEqual(len(batch), 75)

    def test_error_de_un_lote_no_aborta_el_resto(self):
        for i in range(80):
            self.conn.execute(
                """INSERT INTO printings (scryfall_id, name, set_code, lang, is_stub,
                                          source, created_at, updated_at)
                   VALUES (?, 'Relleno', 'fin', 'en', 0, 'test', '2026-01-01', '2026-01-01')""",
                (f"11111111-0000-4000-8000-{i:012d}",),
            )
        client = FakeCollection(self.cards, fail_batches=(0,))
        stats = prices.sync_prices(self.conn, client)
        self.assertEqual(len(stats["errors"]), 1)
        self.assertGreaterEqual(stats["batches"], 2)
        self.assertGreater(stats["cards"], 0)  # el segundo lote si proceso

    def test_not_found_se_cuenta(self):
        client = FakeCollection([])  # no conoce ninguna
        stats = prices.sync_prices(self.conn, client)
        self.assertGreater(stats["not_found"], 0)
        self.assertEqual(stats["cards"], 0)

    def test_guarda_fecha_de_sincronizacion(self):
        prices.sync_prices(self.conn, FakeCollection(self.cards))
        self.assertIsNotNone(db.get_meta(self.conn, "prices_last_sync"))


class TestAutoUpdate(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()
        self.cards = load_fixture_cards()

    def test_is_due_sin_fecha_es_true(self):
        self.assertTrue(prices.is_due(self.conn, 24))

    def test_is_due_con_fecha_reciente_es_false(self):
        db.set_meta(self.conn, "prices_last_sync", db.now_iso())
        self.assertFalse(prices.is_due(self.conn, 24))

    def test_is_due_con_fecha_antigua_es_true(self):
        db.set_meta(self.conn, "prices_last_sync", "2026-01-01T00:00:00+00:00")
        self.assertTrue(prices.is_due(self.conn, 24))

    def test_maybe_auto_update_no_hace_nada_si_es_reciente(self):
        db.set_meta(self.conn, "prices_last_sync", db.now_iso())
        client = FakeCollection(self.cards)
        self.assertIsNone(prices.maybe_auto_update(self.conn, client, 24))
        self.assertEqual(client.batches, [])

    def test_maybe_auto_update_actualiza_si_toca(self):
        db.set_meta(self.conn, "prices_last_sync", "2026-01-01T00:00:00+00:00")
        client = FakeCollection(self.cards)
        stats = prices.maybe_auto_update(self.conn, client, 24)
        self.assertIsNotNone(stats)
        self.assertGreater(stats["cards"], 0)

    def test_se_puede_desactivar(self):
        from app import config

        settings_file = config.SETTINGS_FILE
        previous = settings_file.read_text(encoding="utf-8") if settings_file.exists() else None
        try:
            config.save_settings({"prices_auto_update": False})
            client = FakeCollection(self.cards)
            self.assertIsNone(prices.maybe_auto_update(self.conn, client, 24))
            self.assertEqual(client.batches, [])
        finally:
            if previous is None:
                settings_file.unlink(missing_ok=True)
            else:
                settings_file.write_text(previous, encoding="utf-8")

    def test_sync_prices_limitado_por_set(self):
        client = FakeCollection(load_fixture_cards())
        stats = prices.sync_prices(self.conn, client, set_codes=["fin"])
        sent = {sid for batch in client.batches for sid in batch}
        fin_ids = {
            row["scryfall_id"]
            for row in self.conn.execute(
                "SELECT scryfall_id FROM printings WHERE set_code = 'fin'"
            )
        }
        self.assertTrue(sent)
        self.assertTrue(sent <= fin_ids)
        self.assertGreaterEqual(stats["printings"], len(sent))


if __name__ == "__main__":
    unittest.main()
