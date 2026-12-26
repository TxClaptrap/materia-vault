# SPDX-License-Identifier: MIT
"""Pruebas del bloque 1: historico de valor, alertas de precio, artes con
precio, filtro de repetidas, filtros por color/tipo/coste y pulido de UI."""

from __future__ import annotations

import unittest
from datetime import date, timedelta
from pathlib import Path

from tests.helpers import DbTestCase, ROOT, load_fixture_cards

from app import (
    alerts,
    artcards,
    catalog,
    collection,
    collection_ops,
    db,
    groups,
    history,
    prices,
)
from app.server import Api


def card(**kwargs) -> dict:
    base = {
        "id": "aaaaaaaa-0000-4000-8000-000000000001",
        "oracle_id": "bbbbbbbb-0000-4000-8000-000000000001",
        "name": "Carta bloque 1",
        "set": "fin",
        "set_name": "Final Fantasy",
        "set_type": "expansion",
        "collector_number": "1",
        "rarity": "rare",
        "layout": "normal",
        "lang": "en",
        "finishes": ["nonfoil", "foil"],
        "promo": False,
        "promo_types": [],
        "digital": False,
        "prices": {},
    }
    base.update(kwargs)
    return base


def variant_id(conn, sid, finish, language="en"):
    row = conn.execute(
        "SELECT id FROM variants WHERE scryfall_id=? AND finish=? AND language=?",
        (sid, finish, language),
    ).fetchone()
    return int(row["id"]) if row else None


class FakeCollection:
    """Simula POST /cards/collection sin red."""

    def __init__(self, cards):
        self.cards = {c["id"]: c for c in cards}

    def collection(self, identifiers, batch_size: int = 75):
        data = [self.cards[i] for i in identifiers if i in self.cards]
        not_found = [{"id": i} for i in identifiers if i not in self.cards]
        return {"data": data, "not_found": not_found}


class BaseBloque1(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()

    def db_file(self) -> Path:
        return Path(self.conn.execute("PRAGMA database_list").fetchone()["file"])

    def api(self) -> Api:
        return Api(db_path=self.db_file())


# --------------------------------------------------------------------------
# A) Historico de valor
# --------------------------------------------------------------------------
class TestHistory(BaseBloque1):
    def test_snapshot_valor_guarda_el_dia(self):
        snap = history.snapshot_value(self.conn)
        data = history.value_history(self.conn)
        self.assertEqual(data["count"], 1)
        self.assertTrue(data["single"])
        self.assertEqual(data["points"][0]["day"], snap["day"])
        self.assertEqual(data["points"][0]["total_eur"], snap["total_eur"])
        self.assertEqual(data["points"][0]["collection_units"], snap["collection_units"])

    def test_snapshot_valor_actualiza_el_mismo_dia(self):
        first = history.snapshot_value(self.conn)
        collection_ops.add_to_collection(
            self.conn,
            variant_id(self.conn, load_fixture_cards()[0]["id"], "nonfoil"),
            1,
        )
        data = history.value_history(self.conn)
        self.assertEqual(data["count"], 1)  # sigue habiendo un solo dia
        self.assertGreaterEqual(data["points"][0]["total_eur"], first["total_eur"])

    def test_snapshot_precios_solo_variantes_con_precio(self):
        saved = history.snapshot_prices(self.conn, day="2026-01-02")
        with_price = self.conn.execute(
            "SELECT COUNT(*) AS n FROM variants WHERE price_eur IS NOT NULL"
        ).fetchone()["n"]
        self.assertEqual(saved, with_price)
        rows = self.conn.execute(
            "SELECT COUNT(*) AS n FROM price_history WHERE day='2026-01-02'"
        ).fetchone()["n"]
        self.assertEqual(rows, with_price)
        # Idempotente: repetir el mismo dia no duplica.
        history.snapshot_prices(self.conn, day="2026-01-02")
        again = self.conn.execute(
            "SELECT COUNT(*) AS n FROM price_history WHERE day='2026-01-02'"
        ).fetchone()["n"]
        self.assertEqual(again, with_price)

    def test_snapshot_completo(self):
        snap = history.snapshot(self.conn, day="2026-02-03")
        self.assertEqual(snap["day"], "2026-02-03")
        self.assertGreater(snap["prices"], 0)
        self.assertIn("total_eur", snap["value"])

    def test_value_history_filtra_por_dias_y_ordena(self):
        today = date.today()
        rows = [
            ((today - timedelta(days=40)).isoformat(), 100.0),
            ((today - timedelta(days=10)).isoformat(), 110.0),
            ((today - timedelta(days=1)).isoformat(), 120.0),
            (today.isoformat(), 130.0),
        ]
        for day, total in rows:
            history.snapshot_value(self.conn, day=day)
            self.conn.execute(
                "UPDATE value_history SET total_eur=? WHERE day=?", (total, day)
            )
        week = history.value_history(self.conn, days=7)
        self.assertEqual([p["day"] for p in week["points"]], sorted(
            [(today - timedelta(days=1)).isoformat(), today.isoformat()]
        ))
        month = history.value_history(self.conn, days=30)
        self.assertEqual(month["count"], 3)
        todo = history.value_history(self.conn, days=None)
        self.assertEqual(todo["count"], len(rows))
        self.assertEqual([p["day"] for p in todo["points"]], sorted(p[0] for p in rows))
        self.assertFalse(todo["single"])

    def test_snapshot_se_registra_al_cambiar_la_coleccion(self):
        before = history.value_history(self.conn)["points"][-1]
        self.assertGreater(before["collection_units"], 0)
        collection_ops.reset_collection(self.conn)
        after = history.value_history(self.conn)["points"][-1]
        self.assertEqual(after["collection_units"], 0)
        self.assertEqual(after["total_eur"], 0)

    def test_snapshot_se_registra_al_importar(self):
        self.conn.execute("DELETE FROM value_history")
        self.import_fixture()
        data = history.value_history(self.conn)
        self.assertGreaterEqual(data["count"], 1)
        self.assertGreater(data["points"][-1]["collection_units"], 0)

    def test_api_value_history(self):
        api = self.api()
        history.snapshot_value(self.conn, day="2026-03-01")
        status, payload, _ = api.handle("GET", "/api/value-history", {"days": "90"}, {})
        self.assertEqual(status, 200)
        self.assertIn("points", payload)
        self.assertEqual(payload["days"], 90)
        status, payload, _ = api.handle("GET", "/api/value-history", {"days": "all"}, {})
        self.assertEqual(status, 200)
        self.assertIsNone(payload["days"])
        status, payload, _ = api.handle("GET", "/api/value-history", {}, {})
        self.assertEqual(status, 200)
        self.assertEqual(payload["days"], 90)


class TestHistoryEnSyncPrecios(BaseBloque1):
    def test_sync_prices_guarda_historico(self):
        cards = load_fixture_cards()
        result = prices.sync_prices(self.conn, FakeCollection(cards))
        self.assertEqual(result["history"]["day"], history.today())
        today_rows = self.conn.execute(
            "SELECT COUNT(*) AS n FROM price_history WHERE day = ?",
            (result["history"]["day"],),
        ).fetchone()["n"]
        self.assertGreater(today_rows, 0)
        with_price = self.conn.execute(
            "SELECT COUNT(*) AS n FROM variants WHERE price_eur IS NOT NULL"
        ).fetchone()["n"]
        self.assertEqual(today_rows, with_price)
        value = history.value_history(self.conn)
        self.assertTrue(value["single"])
        self.assertGreater(value["points"][0]["total_eur"], 0)

    def test_refresh_from_cache_guarda_historico(self):
        self.conn.execute("DELETE FROM value_history")
        self.conn.execute("DELETE FROM price_history")
        stats = prices.refresh_from_cache(self.conn)
        self.assertGreater(stats["history"]["prices"], 0)
        self.assertGreater(history.value_history(self.conn)["count"], 0)


# --------------------------------------------------------------------------
# B) Alertas de precio
# --------------------------------------------------------------------------
class TestAlerts(BaseBloque1):
    def setUp(self):
        super().setUp()
        self.sid = "cccccccc-0000-4000-8000-0000000000a1"
        catalog.upsert_printing(
            self.conn,
            card(
                id=self.sid,
                oracle_id="dddddddd-0000-4000-8000-0000000000a1",
                name="Carta alertas",
                collector_number="901",
                prices={"eur": "5.00", "eur_foil": "9.00"},
            ),
            inclusion_source="set",
        )
        self.gk = groups.group_key(self.conn, variant_id(self.conn, self.sid, "nonfoil"))

    def test_precio_actual_por_acabado(self):
        self.assertEqual(alerts.current_price(self.conn, self.gk, "nonfoil"), 5.0)
        self.assertEqual(alerts.current_price(self.conn, self.gk, "foil"), 9.0)

    def test_crear_alerta_esperando(self):
        a = alerts.create_alert(self.conn, self.gk, "nonfoil", 4.0)
        self.assertEqual(a["status"], "waiting")
        self.assertFalse(a["triggered"])
        self.assertEqual(a["max_price"], 4.0)
        self.assertEqual(a["current_price"], 5.0)
        self.assertEqual(a["name"], "Carta alertas")

    def test_crear_alerta_ya_por_debajo_se_dispara(self):
        a = alerts.create_alert(self.conn, self.gk, "nonfoil", 6.0)
        self.assertEqual(a["status"], "triggered")
        self.assertTrue(a["triggered_at"])

    def test_una_alerta_por_grupo_y_acabado(self):
        alerts.create_alert(self.conn, self.gk, "nonfoil", 4.0)
        second = alerts.create_alert(self.conn, self.gk, "nonfoil", 3.0)
        self.assertEqual(second["max_price"], 3.0)
        total = alerts.alerts_summary(self.conn)["total"]
        self.assertEqual(total, 1)
        # Otro acabado es otra alerta.
        alerts.create_alert(self.conn, self.gk, "foil", 8.0)
        self.assertEqual(alerts.alerts_summary(self.conn)["total"], 2)

    def test_validaciones(self):
        with self.assertRaises(ValueError):
            alerts.create_alert(self.conn, "", "nonfoil", 3.0)
        with self.assertRaises(ValueError):
            alerts.create_alert(self.conn, self.gk, "etched", 3.0)
        with self.assertRaises(ValueError):
            alerts.create_alert(self.conn, self.gk, "nonfoil", 0)
        with self.assertRaises(ValueError):
            alerts.create_alert(self.conn, self.gk, "nonfoil", -2)
        with self.assertRaises(ValueError):
            alerts.create_alert(self.conn, self.gk, "nonfoil", "mucho")
        with self.assertRaises(ValueError):
            alerts.create_alert(self.conn, "no|existe|nada", "nonfoil", 3.0)

    def test_se_dispara_tras_sync_simulado(self):
        a = alerts.create_alert(self.conn, self.gk, "nonfoil", 4.0)
        self.assertEqual(a["status"], "waiting")
        # Simula precios nuevos mas bajos para esa impresion.
        low = [
            card(id=self.sid, oracle_id="dddddddd-0000-4000-8000-0000000000a1",
                 name="Carta alertas", collector_number="901",
                 prices={"eur": "3.50", "eur_foil": "9.00"})
        ]
        result = prices.sync_prices(self.conn, FakeCollection(low))
        self.assertGreaterEqual(result["alerts_triggered"], 1)
        after = alerts.get_alert(self.conn, a["id"])
        self.assertEqual(after["status"], "triggered")
        self.assertTrue(after["triggered_at"])
        self.assertEqual(after["current_price"], 3.5)

    def test_no_se_dispara_si_el_precio_sigue_arriba(self):
        a = alerts.create_alert(self.conn, self.gk, "nonfoil", 4.0)
        high = [
            card(id=self.sid, oracle_id="dddddddd-0000-4000-8000-0000000000a1",
                 name="Carta alertas", collector_number="901",
                 prices={"eur": "5.50", "eur_foil": "9.00"})
        ]
        result = prices.sync_prices(self.conn, FakeCollection(high))
        self.assertEqual(result["alerts_triggered"], 0)
        self.assertEqual(alerts.get_alert(self.conn, a["id"])["status"], "waiting")

    def test_ack_y_borrado(self):
        a = alerts.create_alert(self.conn, self.gk, "nonfoil", 6.0)  # ya saltada
        self.assertEqual(alerts.alerts_summary(self.conn)["triggered"], 1)
        acked = alerts.ack_alert(self.conn, a["id"])
        self.assertEqual(acked["status"], "ack")
        self.assertFalse(acked["active"])
        self.assertEqual(alerts.alerts_summary(self.conn)["triggered"], 0)
        self.assertTrue(alerts.delete_alert(self.conn, a["id"]))
        self.assertIsNone(alerts.get_alert(self.conn, a["id"]))
        self.assertFalse(alerts.delete_alert(self.conn, a["id"]))
        self.assertIsNone(alerts.ack_alert(self.conn, 99999))

    def test_evaluar_solo_activas(self):
        a = alerts.create_alert(self.conn, self.gk, "nonfoil", 4.0)
        alerts.ack_alert(self.conn, a["id"])
        result = alerts.evaluate_alerts(self.conn)
        self.assertEqual(result["checked"], 0)

    def test_alertas_en_ficha_de_grupo(self):
        alerts.create_alert(self.conn, self.gk, "nonfoil", 4.0)
        detail = groups.group_detail(self.conn, self.gk)
        self.assertEqual(len(detail["alerts"]), 1)
        self.assertEqual(detail["alerts"][0]["finish"], "nonfoil")
        self.assertEqual(detail["alerts"][0]["max_price"], 4.0)
        prices = {f["finish"]: f["price"] for f in detail["finishes"]}
        self.assertEqual(prices["nonfoil"], 5.0)
        self.assertEqual(prices["foil"], 9.0)

    def test_api_alertas(self):
        api = self.api()
        status, created, _ = api.handle(
            "POST", "/api/alerts", {},
            {"group_key": self.gk, "finish": "nonfoil", "max_price": 4.0},
        )
        self.assertEqual(status, 201)
        self.assertEqual(created["status"], "waiting")
        status, listing, _ = api.handle("GET", "/api/alerts", {}, {})
        self.assertEqual(status, 200)
        self.assertEqual(listing["total"], 1)
        self.assertEqual(listing["summary"]["active"], 1)

        status, summary, _ = api.handle("GET", "/api/summary", {}, {})
        self.assertEqual(status, 200)
        self.assertIn("alerts", summary)
        self.assertEqual(summary["alerts"]["total"], 1)

        # crear repetida actualiza la misma alerta
        status, updated, _ = api.handle(
            "POST", "/api/alerts", {},
            {"group_key": self.gk, "finish": "nonfoil", "max_price": 6.0},
        )
        self.assertEqual(status, 201)
        self.assertEqual(updated["status"], "triggered")
        self.assertEqual(listing["total"], 1)

        status, acked, _ = api.handle("POST", f"/api/alerts/{updated['id']}/ack", {}, {})
        self.assertEqual(status, 200)
        self.assertEqual(acked["status"], "ack")

        status, _, _ = api.handle("DELETE", f"/api/alerts/{updated['id']}", {}, {})
        self.assertEqual(status, 200)
        status, _, _ = api.handle("DELETE", f"/api/alerts/{updated['id']}", {}, {})
        self.assertEqual(status, 404)

    def test_api_alerta_invalida(self):
        api = self.api()
        status, payload, _ = api.handle(
            "POST", "/api/alerts", {},
            {"group_key": self.gk, "finish": "nonfoil", "max_price": -1},
        )
        self.assertEqual(status, 400)
        self.assertIn("error", payload)


# --------------------------------------------------------------------------
# C) Artes con precio
# --------------------------------------------------------------------------
class TestArtPrices(BaseBloque1):
    def setUp(self):
        super().setUp()
        self.art_sid = "eeeeeeee-0000-4000-8000-0000000000c1"
        catalog.upsert_printing(
            self.conn,
            card(
                id=self.art_sid,
                oracle_id="ffffffff-0000-4000-8000-0000000000c1",
                name="Arte con precio",
                set="afin",
                set_name="Final Fantasy Art Series",
                set_type="memorabilia",
                collector_number="901",
                layout="art_series",
                rarity="common",
                finishes=["nonfoil"],
                prices={"eur": "1.11"},
            ),
            inclusion_source=None,
        )
        self.conn.execute(
            """INSERT INTO artcard_catalog
                   (set_code, collector_number, name, variant, scryfall_id, image_normal, source)
               VALUES ('afin','901','Arte con precio','normal',?, 'https://x/normal.jpg', 'test')""",
            (self.art_sid,),
        )
        self.conn.execute(
            """INSERT INTO artcard_catalog
                   (set_code, collector_number, name, variant, scryfall_id, image_normal, source)
               VALUES ('afin','901','Arte con precio','gold_stamped',NULL,'https://x/gold.jpg','test')"""
        )
        self.normal_id = artcards.create_artcard(
            self.conn, name="Arte con precio", set_code="afin", collector_number="901",
            variant="normal", scryfall_id=self.art_sid, source="test",
        )
        self.gold_id = artcards.create_artcard(
            self.conn, name="Arte con precio", set_code="afin", collector_number="901",
            variant="gold_stamped", scryfall_id=None, source="test",
        )
        self.sin_id = artcards.create_artcard(
            self.conn, name="Arte sin precio", set_code="afin", collector_number="999",
            variant="normal", scryfall_id=None, source="test",
        )

    def test_precio_en_arte_normal(self):
        row = artcards.get_artcard(self.conn, self.normal_id)
        self.assertAlmostEqual(row["price_eur"], 1.11, places=2)

    def test_gold_stamped_comparte_precio_con_la_normal(self):
        row = artcards.get_artcard(self.conn, self.gold_id)
        self.assertAlmostEqual(row["price_eur"], 1.11, places=2)

    def test_arte_sin_precio_es_none(self):
        row = artcards.get_artcard(self.conn, self.sin_id)
        self.assertIsNone(row["price_eur"])

    def test_listado_enriquecido(self):
        rows = {r["id"]: r for r in artcards.list_artcards(self.conn)}
        self.assertAlmostEqual(rows[self.normal_id]["price_eur"], 1.11, places=2)
        self.assertAlmostEqual(rows[self.gold_id]["price_eur"], 1.11, places=2)
        self.assertIsNone(rows[self.sin_id]["price_eur"])

    def test_api_artcards_incluye_precio(self):
        api = self.api()
        status, payload, _ = api.handle("GET", "/api/artcards", {"owned": "0"}, {})
        self.assertEqual(status, 200)
        by_id = {r["id"]: r for r in payload["items"]}
        self.assertIn("price_eur", by_id[self.normal_id])
        status, detail, _ = api.handle("GET", f"/api/artcards/{self.gold_id}", {}, {})
        self.assertEqual(status, 200)
        self.assertAlmostEqual(detail["price_eur"], 1.11, places=2)


# --------------------------------------------------------------------------
# D) Filtro de repetidas
# --------------------------------------------------------------------------
class TestRepeatedFilter(BaseBloque1):
    def setUp(self):
        super().setUp()
        self.sid = "aaaaaaaa-0000-4000-8000-0000000000d1"
        catalog.upsert_printing(
            self.conn,
            card(
                id=self.sid,
                oracle_id="bbbbbbbb-0000-4000-8000-0000000000d1",
                name="Repetida de prueba",
                collector_number="902",
                prices={"eur": "2.00", "eur_foil": "4.00"},
            ),
            inclusion_source="set",
        )
        self.vid = variant_id(self.conn, self.sid, "nonfoil")
        collection_ops.add_to_collection(self.conn, self.vid, 3)

    def test_solo_grupos_con_mas_de_una_copia(self):
        data = groups.collection_groups(self.conn, repeated=True, per_page=200)
        self.assertTrue(data["items"])
        for row in data["items"]:
            self.assertGreater(row["quantity"], 1)
        all_rows = groups.collection_groups(self.conn, per_page=200)
        self.assertGreater(all_rows["total"], data["total"])
        gk = groups.group_key(self.conn, self.vid)
        self.assertIn(gk, {r["group_key"] for r in data["items"]})
        single = [r for r in all_rows["items"] if r["group_key"] != gk]
        self.assertTrue(any(r["quantity"] == 1 for r in single))

    def test_se_combina_con_otros_filtros(self):
        by_name = groups.collection_groups(self.conn, q="Repetida", repeated=True, per_page=200)
        self.assertEqual(by_name["total"], 1)
        # sin repetidas con ese nombre, el grupo tambien aparece (tiene 3 copias)
        self.assertEqual(
            [r["group_key"] for r in by_name["items"]],
            [groups.group_key(self.conn, self.vid)],
        )
        by_finish = groups.collection_groups(
            self.conn, finish="foil", repeated=True, per_page=200
        )
        gks = {r["group_key"] for r in by_finish["items"]}
        self.assertNotIn(groups.group_key(self.conn, self.vid), gks)  # no tenemos foil

    def test_api_repeated(self):
        api = self.api()
        status, payload, _ = api.handle(
            "GET", "/api/collection", {"repeated": "1", "per_page": "200"}, {}
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["items"])
        self.assertTrue(all(i["quantity"] > 1 for i in payload["items"]))
        status, all_payload, _ = api.handle("GET", "/api/collection", {"per_page": "200"}, {})
        self.assertGreater(all_payload["total"], payload["total"])
        status, off, _ = api.handle("GET", "/api/collection", {"repeated": "0"}, {})
        self.assertEqual(off["total"], all_payload["total"])


# --------------------------------------------------------------------------
# E) Filtros por color, tipo y coste
# --------------------------------------------------------------------------
class TestExtendedFilters(BaseBloque1):
    def setUp(self):
        super().setUp()
        self.conn.execute("DELETE FROM collection_items")
        self.cards = [
            ("e1", "901", "Mono blanco", ["W"], "Creature — Soldier", 2, "2.00"),
            ("e2", "902", "Azul rojo", ["U", "R"], "Instant", 1, "3.00"),
            ("e3", "903", "Incoloro", [], "Artifact", 0, "1.00"),
            ("e4", "904", "Verde caro", ["G"], "Enchantment", 7, "4.00"),
            ("e5", "905", "Tierra", ["W"], "Land", 0, "0.50"),
        ]
        for suffix, number, name, colors, type_line, cmc, price in self.cards:
            sid = f"aaaaaaaa-0000-4000-8000-0000000000{suffix}"
            catalog.upsert_printing(
                self.conn,
                card(
                    id=sid,
                    oracle_id=f"bbbbbbbb-0000-4000-8000-0000000000{suffix}",
                    name=name,
                    collector_number=number,
                    color_identity=colors,
                    type_line=type_line,
                    cmc=cmc,
                    prices={"eur": price, "eur_foil": price},
                ),
                inclusion_source="set",
            )
            # El nombre que se muestra sale de la impresion y de la variante.
            collection_ops.add_to_collection(
                self.conn, variant_id(self.conn, sid, "nonfoil"), 1
            )
        # Refresca el nombre visible: upsert_printing ya lo guarda en printings.name.

    def names(self, **kwargs):
        data = groups.collection_groups(self.conn, per_page=500, **kwargs)
        return {r["name"] for r in data["items"]}

    def test_color_simple(self):
        self.assertEqual(self.names(color="W"), {"Mono blanco", "Tierra"})
        self.assertEqual(self.names(color="U"), {"Azul rojo"})
        self.assertEqual(self.names(color="G"), {"Verde caro"})
        self.assertEqual(self.names(color="B"), set())

    def test_multicolor_y_incoloro(self):
        self.assertEqual(self.names(color="multicolor"), {"Azul rojo"})
        self.assertEqual(self.names(color="colorless"), {"Incoloro"})

    def test_tipo(self):
        self.assertEqual(self.names(card_type="Creature"), {"Mono blanco"})
        self.assertEqual(self.names(card_type="Instant"), {"Azul rojo"})
        self.assertEqual(self.names(card_type="Land"), {"Tierra"})
        self.assertEqual(self.names(card_type="Artifact"), {"Incoloro"})

    def test_coste(self):
        self.assertEqual(self.names(cmc_min=0, cmc_max=1), {"Azul rojo", "Incoloro", "Tierra"})
        self.assertEqual(self.names(cmc_min=7), {"Verde caro"})
        self.assertEqual(self.names(cmc_min="2", cmc_max="2"), {"Mono blanco"})
        self.assertEqual(self.names(cmc_min=3, cmc_max=6), set())

    def test_combinado_con_otros_filtros(self):
        self.assertEqual(self.names(color="W", card_type="Land"), {"Tierra"})
        self.assertEqual(self.names(color="W", card_type="Creature", cmc_max=2), {"Mono blanco"})
        self.assertEqual(self.names(color="W", finish="nonfoil", card_type="Creature"), {"Mono blanco"})
        # En la coleccion de prueba no hay ninguna copia foil: el filtro la excluye.
        self.assertEqual(self.names(color="W", finish="foil"), set())

    def test_filtros_en_faltantes(self):
        data = groups.missing_groups(self.conn, color="W", per_page=500)
        for row in data["items"]:
            self.assertIn('"W"', row["color_identity"] or "[]")
        typed = groups.missing_groups(self.conn, card_type="Creature", cmc_min=2, per_page=500)
        self.assertTrue(all("CREATURE" in (row["type_line"] or "").upper() for row in typed["items"]))
        self.assertTrue(all(float(row["cmc"] or 0) >= 2 for row in typed["items"]))

    def test_api_filtros_ampliados(self):
        api = self.api()
        status, payload, _ = api.handle(
            "GET", "/api/collection", {"color": "W", "type": "Creature", "per_page": "200"}, {}
        )
        self.assertEqual(status, 200)
        self.assertEqual({r["name"] for r in payload["items"]}, {"Mono blanco"})
        status, payload, _ = api.handle(
            "GET", "/api/collection", {"cmc_min": "0", "cmc_max": "1", "per_page": "200"}, {}
        )
        self.assertEqual(status, 200)
        self.assertEqual({r["name"] for r in payload["items"]}, {"Azul rojo", "Incoloro", "Tierra"})
        status, missing, _ = api.handle("GET", "/api/missing", {"color": "U", "per_page": "500"}, {})
        self.assertEqual(status, 200)
        self.assertTrue(all('"U"' in (r["color_identity"] or "[]") for r in missing["items"]))

    def test_filters_expone_colores_tipos_y_coste(self):
        options = collection.filter_options(self.conn)
        self.assertEqual([c["value"] for c in options["colors"]],
                         ["W", "U", "B", "R", "G", "multicolor", "colorless"])
        self.assertIn("Creature", [t["value"] for t in options["types"]])
        self.assertIn("Land", [t["value"] for t in options["types"]])
        self.assertIn("min", options["cmc"])
        self.assertIn("max", options["cmc"])


# --------------------------------------------------------------------------
# F) UI estática: filtros, gráfica, alertas, esqueletos y móvil
# --------------------------------------------------------------------------
class TestUiBloque1(unittest.TestCase):
    def setUp(self):
        self.html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.css = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")

    # --- A) histórico ---
    def test_grafica_svg_propia(self):
        self.assertIn('id="value-history-chart"', self.html)
        self.assertIn('id="value-history-days"', self.html)
        self.assertIn("data-history-days", self.html)
        self.assertIn("function renderValueChart", self.js)
        self.assertIn("<svg class=\"chart-svg\"", self.js)
        self.assertIn("<polyline class=\"chart-line\"", self.js)
        self.assertIn("/api/value-history", self.js)
        self.assertIn(".chart-svg", self.css)
        # no librerías externas
        self.assertNotIn("http://", self.html.replace("http://www.w3.org", ""))
        self.assertNotIn("<script src=\"http", self.html)
        self.assertNotIn("chart.js", self.html.lower())

    def test_estado_vacio_del_historico(self):
        self.assertIn("histórico empieza", self.js)
        self.assertIn("Scryfall solo publica el precio del día", self.js)

    # --- B) alertas ---
    def test_pestana_alertas(self):
        self.assertIn('data-tab="alertas"', self.html)
        self.assertIn('id="tab-alertas"', self.html)
        self.assertIn('id="alerts-badge"', self.html)
        self.assertIn('id="alerts-list"', self.html)
        self.assertIn("function loadAlerts", self.js)
        self.assertIn("/api/alerts", self.js)
        self.assertIn("Marcar vista", self.js)
        self.assertIn("data-alert-ack", self.js)
        self.assertIn("data-alert-delete", self.js)
        self.assertIn("alert-row", self.css)
        self.assertIn("tab-badge", self.css)

    def test_alertas_en_la_ficha(self):
        self.assertIn("Avisarme si baja de X €", self.js)
        self.assertIn("data-alert-save", self.js)
        self.assertIn("data-alert-remove", self.js)
        self.assertIn("Alertas de precio", self.js)
        self.assertIn("modal-alerts", self.css)

    # --- C) artes con precio ---
    def test_artes_muestran_precio(self):
        self.assertIn("a.price_eur", self.js)
        self.assertIn("art-row", self.css)
        self.assertIn("Precio estimado", self.js)

    # --- D) repetidas ---
    def test_filtro_repetidas(self):
        self.assertIn('name="repeated"', self.html)
        self.assertIn("Repetidas", self.html)
        # El formulario manda "repeated=1" y el backend lo lee con _truthy.
        self.assertIn('value="1"', self.html)
        self.assertIn('_truthy(query.get("repeated"))', (ROOT / "app" / "server.py").read_text(encoding="utf-8"))

    # --- E) filtros ---
    def test_panel_de_filtros_plegable_y_chips(self):
        # Patron unificado: cada pestana con filtros tiene un menu .menu que
        # arranca cerrado (coleccion, faltantes, ignoradas y listas; artes es
        # ahora una categoria dentro de coleccion/faltantes).
        self.assertEqual(self.html.count("data-filter-toggle"), 4)
        self.assertEqual(self.html.count("data-filter-clear"), 4)
        self.assertNotIn('class="filter-panel"', self.html)
        self.assertIn("filter-count", self.html)
        self.assertIn("filter-chips", self.html)
        self.assertIn(".menu-panel[hidden]", self.css)
        self.assertIn("data-filter-remove", self.js)
        self.assertIn("function clearFilters", self.js)
        self.assertIn("function activeFilterKeys", self.js)
        # El orden ("sort") viaja en la peticion aunque no cuente como filtro activo.
        self.assertNotIn("delete out.sort", self.js)
        self.assertIn("function initFilterPanels", self.js)
        # Los filtros arrancan cerrados siempre (no se abren solos en escritorio).
        self.assertIn("setFilterPanelOpen(tab, false)", self.js)
        self.assertNotIn('matchMedia("(max-width: 760px)")', self.js)

    def test_etiquetas_cortas_en_los_selects(self):
        for largo in ("Todos los sets", "Todos los acabados", "Todos los idiomas",
                      "Todas las rarezas", "Ordenar:"):
            self.assertNotIn(largo, self.html)
        for corto in (">Set<", ">Rareza<", ">Acabado<", ">Idioma<", ">Color<", ">Tipo<"):
            self.assertIn(corto, self.html)

    def test_selects_de_color_tipo_y_coste(self):
        for name in ('name="color"', 'name="type"', 'name="cmc_min"', 'name="cmc_max"'):
            self.assertIn(name, self.html)
        self.assertIn("data.colors", self.js)
        self.assertIn("data.types", self.js)

    def test_filtros_en_localstorage(self):
        self.assertIn("localStorage", self.js)
        self.assertIn("ffmtg.filters.", self.js)
        self.assertIn("function restoreFilters", self.js)
        self.assertIn("function persistFilters", self.js)

    # --- F) pulido y móvil ---
    def test_altura_y_espaciado_uniformes(self):
        self.assertIn("--control-h: 36px", self.css)
        self.assertIn("min-height: var(--control-h)", self.css)
        self.assertIn("--sp-1", self.css)

    def test_esqueletos_y_fade_de_imagenes(self):
        self.assertIn("skeleton", self.css)
        self.assertIn("@keyframes shimmer", self.css)
        self.assertIn("function showSkeletons", self.js)
        self.assertIn("function withSkeleton", self.js)
        self.assertIn("@keyframes img-in", self.css)

    def test_estados_vacios_y_foco(self):
        self.assertIn("function emptyState", self.js)
        self.assertIn(".empty-state", self.css)
        self.assertIn(":focus-visible", self.css)

    def test_responsive_360(self):
        self.assertIn("@media (max-width: 420px)", self.css)
        self.assertIn("repeat(2, minmax(0, 1fr))", self.css)
        self.assertIn("overflow-x: auto", self.css)  # pestanas con scroll horizontal

    def test_movil_pestanas_pegadas_arriba(self):
        self.assertIn(".tabs { top: 0;", self.css)


if __name__ == "__main__":
    unittest.main()
