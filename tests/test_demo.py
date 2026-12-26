# SPDX-License-Identifier: MIT
"""Datos de prueba y comandos nuevos de la CLI."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app import db, demo


def _conn(tmp: Path) -> sqlite3.Connection:
    conn = db.connect(tmp / "test.db")
    db.init_db(conn)
    return conn


def _seed_printings(conn, count: int = 40) -> None:
    for i in range(count):
        conn.execute(
            """INSERT INTO printings
                   (scryfall_id, oracle_id, name, set_code, set_name, collector_number,
                    collector_number_sort, rarity, lang, finishes, is_stub)
               VALUES (?, ?, ?, 'fin', 'Final Fantasy', ?, ?, ?, 'en', ?, 0)""",
            (
                f"00000000-0000-4000-8000-{i:012d}",
                f"oracle-{i}",
                f"Carta {i}",
                str(i + 1),
                i + 1,
                ["common", "uncommon", "rare", "mythic"][i % 4],
                json.dumps(["nonfoil", "foil"]),
            ),
        )


class TestDemoData(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = _conn(Path(self.tmp.name))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_sin_catalogo_falla(self):
        with self.assertRaises(ValueError):
            demo.load_demo_data(self.conn)

    def test_genera_coleccion_historico_y_listas(self):
        _seed_printings(self.conn)
        stats = demo.load_demo_data(self.conn, days=30, max_cards=20)

        self.assertEqual(stats["cards"], 20)
        self.assertGreater(stats["units"], 0)
        self.assertEqual(stats["days"], 30)
        self.assertGreater(stats["value_eur"], 0)

        items = self.conn.execute("SELECT COUNT(*) AS n FROM collection_items").fetchone()["n"]
        self.assertEqual(items, 20)

        points = self.conn.execute("SELECT COUNT(*) AS n FROM value_history").fetchone()["n"]
        self.assertEqual(points, 30)

        lists = self.conn.execute("SELECT COUNT(*) AS n FROM custom_lists").fetchone()["n"]
        self.assertEqual(lists, len(demo.DEMO_LISTS))

        alerts = self.conn.execute("SELECT COUNT(*) AS n FROM price_alerts").fetchone()["n"]
        self.assertGreater(alerts, 0)

    def test_es_determinista(self):
        _seed_printings(self.conn)
        first = demo.load_demo_data(self.conn, days=10, max_cards=10)
        prices_a = [
            row["price_eur"]
            for row in self.conn.execute("SELECT price_eur FROM variants ORDER BY id")
        ]
        second = demo.load_demo_data(self.conn, days=10, max_cards=10)
        prices_b = [
            row["price_eur"]
            for row in self.conn.execute("SELECT price_eur FROM variants ORDER BY id")
        ]
        self.assertEqual(first["cards"], second["cards"])
        self.assertEqual(prices_a, prices_b)

    def test_reemplaza_la_coleccion_anterior(self):
        _seed_printings(self.conn)
        demo.load_demo_data(self.conn, days=5, max_cards=10)
        demo.load_demo_data(self.conn, days=5, max_cards=5)
        items = self.conn.execute("SELECT COUNT(*) AS n FROM collection_items").fetchone()["n"]
        self.assertEqual(items, 5)

    def test_keep_anade_encima(self):
        _seed_printings(self.conn)
        demo.load_demo_data(self.conn, days=5, max_cards=10)
        demo.load_demo_data(self.conn, days=5, max_cards=10, replace=False)
        items = self.conn.execute("SELECT COUNT(*) AS n FROM collection_items").fetchone()["n"]
        self.assertEqual(items, 20)

    def test_usa_el_precio_real_si_existe(self):
        """Si la impresion trae precio de Scryfall, el ejemplo lo usa."""
        _seed_printings(self.conn, 40)
        for i in range(40):
            sid = f"00000000-0000-4000-8000-{i:012d}"
            self.conn.execute(
                "UPDATE printings SET raw_json = ? WHERE scryfall_id = ?",
                (json.dumps({"prices": {"eur": "12.50", "eur_foil": "30.00"}}), sid),
            )
        demo.load_demo_data(self.conn, days=5, max_cards=20)
        rows = self.conn.execute(
            """SELECT v.price_eur, v.price_source FROM collection_items ci
               JOIN variants v ON v.id = ci.variant_id"""
        ).fetchall()
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(row["price_source"], "scryfall:cardmarket")
            self.assertIn(row["price_eur"], (12.5, 30.0))

    def test_inventa_precio_si_no_hay(self):
        _seed_printings(self.conn)
        demo.load_demo_data(self.conn, days=5, max_cards=10)
        rows = self.conn.execute(
            "SELECT price_source FROM variants WHERE price_eur IS NOT NULL"
        ).fetchall()
        self.assertTrue(rows)
        self.assertTrue(all(r["price_source"] == "demo" for r in rows))


class TestCliNuevosComandos(unittest.TestCase):
    def test_parser_tiene_download_images_y_demo_data(self):
        from app.cli import build_parser

        parser = build_parser()
        args = parser.parse_args(["download-images"])
        self.assertEqual(args.func.__name__, "cmd_download_images")
        self.assertIn("small", args.sizes)

        args = parser.parse_args(["demo-data", "--days", "30", "--cards", "50"])
        self.assertEqual(args.func.__name__, "cmd_demo_data")
        self.assertEqual(args.days, 30)
        self.assertEqual(args.cards, 50)
        self.assertFalse(args.keep)


if __name__ == "__main__":
    unittest.main()
