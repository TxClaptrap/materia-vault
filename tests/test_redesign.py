# SPDX-License-Identifier: MIT
"""Pruebas del rediseno: una tarjeta por impresion, NF/F, revalorizacion."""

from __future__ import annotations

import unittest

from tests.helpers import DbTestCase

from app import catalog, collection_ops, groups


def card(**kwargs) -> dict:
    base = {
        "id": "aaaaaaaa-0000-4000-8000-000000000001",
        "oracle_id": "bbbbbbbb-0000-4000-8000-000000000001",
        "name": "Carta rediseno",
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


class RedesignTestCase(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()
        self.ids = {}
        for index, number in enumerate(("901", "902", "903", "904"), start=1):
            sid = f"dddddddd-0000-4000-8000-0000000000{index:02d}"
            catalog.upsert_printing(
                self.conn,
                card(
                    id=sid,
                    oracle_id=f"eeeeeeee-0000-4000-8000-0000000000{index:02d}",
                    name=f"Rediseno {number}",
                    collector_number=number,
                ),
            )
            self.ids[number] = sid

    def group_of(self, number):
        return groups.group_key(self.conn, variant_id(self.conn, self.ids[number], "nonfoil"))

    def row_for(self, number):
        data = groups.collection_groups(self.conn, q=f"Rediseno {number}", per_page=50)
        return data["items"][0] if data["items"] else None


class TestOneCardPerPrinting(RedesignTestCase):
    def test_solo_nonfoil(self):
        collection_ops.add_to_collection(
            self.conn, variant_id(self.conn, self.ids["901"], "nonfoil"), 1
        )
        row = self.row_for("901")
        self.assertIsNotNone(row)
        finishes = {f["finish"]: f for f in row["finishes"]}
        self.assertEqual(finishes["nonfoil"]["owned"], 1)
        self.assertEqual(finishes["foil"]["owned"], 0)

    def test_solo_foil(self):
        collection_ops.add_to_collection(
            self.conn, variant_id(self.conn, self.ids["902"], "foil"), 1
        )
        row = self.row_for("902")
        finishes = {f["finish"]: f for f in row["finishes"]}
        self.assertEqual(finishes["nonfoil"]["owned"], 0)
        self.assertEqual(finishes["foil"]["owned"], 1)

    def test_ambas(self):
        collection_ops.add_to_collection(
            self.conn, variant_id(self.conn, self.ids["903"], "nonfoil"), 1
        )
        collection_ops.add_to_collection(
            self.conn, variant_id(self.conn, self.ids["903"], "foil"), 2
        )
        data = groups.collection_groups(self.conn, q="Rediseno 903", per_page=50)
        self.assertEqual(len(data["items"]), 1)  # una sola tarjeta
        row = data["items"][0]
        finishes = {f["finish"]: f for f in row["finishes"]}
        self.assertEqual(finishes["nonfoil"]["owned"], 1)
        self.assertEqual(finishes["foil"]["owned"], 2)
        self.assertEqual(row["quantity"], 3)

    def test_ninguna_no_aparece_en_coleccion(self):
        self.assertIsNone(self.row_for("904"))

    def test_solo_acabados_reales(self):
        # Solo nonfoil en el catálogo: no debe inventar foil.
        catalog.upsert_printing(
            self.conn,
            card(
                id="dddddddd-0000-4000-8000-000000000099",
                oracle_id="eeeeeeee-0000-4000-8000-000000000099",
                name="Rediseno solo NF",
                collector_number="905",
                finishes=["nonfoil"],
            ),
        )
        collection_ops.add_to_collection(
            self.conn,
            variant_id(self.conn, "dddddddd-0000-4000-8000-000000000099", "nonfoil"),
            1,
        )
        data = groups.collection_groups(self.conn, q="Rediseno solo NF", per_page=50)
        finishes = {f["finish"] for f in data["items"][0]["finishes"]}
        self.assertEqual(finishes, {"nonfoil"})


class TestMissingOneCard(RedesignTestCase):
    def test_nf_owned_y_f_missing_aparece_una_vez(self):
        collection_ops.add_to_collection(
            self.conn, variant_id(self.conn, self.ids["901"], "nonfoil"), 1
        )
        data = groups.missing_groups(self.conn, q="Rediseno 901", per_page=50)
        self.assertEqual(len(data["items"]), 1)
        row = data["items"][0]
        finishes = {f["finish"]: f for f in row["finishes"]}
        self.assertFalse(finishes["nonfoil"]["missing"])
        self.assertTrue(finishes["foil"]["missing"])

    def test_ambas_owned_no_aparece(self):
        for finish in ("nonfoil", "foil"):
            collection_ops.add_to_collection(
                self.conn, variant_id(self.conn, self.ids["903"], finish), 1
            )
        data = groups.missing_groups(self.conn, q="Rediseno 903", per_page=50)
        self.assertEqual(data["items"], [])

    def test_filtro_por_acabado(self):
        collection_ops.add_to_collection(
            self.conn, variant_id(self.conn, self.ids["901"], "nonfoil"), 1
        )
        data = groups.missing_groups(self.conn, finish="foil", per_page=1000)
        self.assertTrue(data["items"])
        for item in data["items"]:
            self.assertTrue(any(f["finish"] == "foil" for f in item["finishes"]))
        data_nf = groups.missing_groups(self.conn, finish="nonfoil", per_page=1000)
        self.assertTrue(all(any(f["finish"] == "nonfoil" for f in i["finishes"]) for i in data_nf["items"]))


class TestIgnoredGrouped(RedesignTestCase):
    def test_ignoradas_agrupadas_y_restaurar_todas(self):
        gk = self.group_of("901")
        groups.ignore_group(self.conn, gk, "nonfoil", "no")
        groups.ignore_group(self.conn, gk, "foil", "no")

        data = groups.list_ignored_groups(self.conn)
        self.assertEqual(data["total"], 1)
        self.assertEqual(sorted(data["items"][0]["finishes"]), ["foil", "nonfoil"])

        groups.restore_group_all(self.conn, gk)
        self.assertEqual(groups.list_ignored_groups(self.conn)["total"], 0)


class TestEnglishImage(RedesignTestCase):
    def test_prefiere_ingles(self):
        sid_en = "dddddddd-0000-4000-8000-0000000000a1"
        sid_ja = "dddddddd-0000-4000-8000-0000000000a2"
        oracle = "eeeeeeee-0000-4000-8000-0000000000a1"
        catalog.upsert_printing(
            self.conn,
            card(id=sid_en, oracle_id=oracle, name="Rediseno EN", collector_number="906",
                 lang="en", image_uris={"normal": "https://x/en-normal.jpg", "small": "https://x/en-small.jpg"}),
        )
        catalog.upsert_printing(
            self.conn,
            card(id=sid_ja, oracle_id=oracle, name="Rediseno EN", collector_number="906",
                 lang="ja", image_uris={"normal": "https://x/ja-normal.jpg", "small": "https://x/ja-small.jpg"}),
        )
        collection_ops.add_to_collection(self.conn, variant_id(self.conn, sid_ja, "nonfoil", "ja"), 1)

        data = groups.collection_groups(self.conn, q="Rediseno EN", per_page=50)
        row = data["items"][0]
        self.assertIn("/en-normal.jpg", row["image_normal"])
        self.assertEqual(row["scryfall_id"], sid_en)

    def test_fallback_sin_ingles(self):
        sid_ja = "dddddddd-0000-4000-8000-0000000000b2"
        catalog.upsert_printing(
            self.conn,
            card(id=sid_ja, oracle_id="eeeeeeee-0000-4000-8000-0000000000b2",
                 name="Rediseno JA", collector_number="907", lang="ja",
                 image_uris={"normal": "https://x/ja-only.jpg", "small": "https://x/ja-only-s.jpg"}),
        )
        collection_ops.add_to_collection(self.conn, variant_id(self.conn, sid_ja, "nonfoil", "ja"), 1)
        data = groups.collection_groups(self.conn, q="Rediseno JA", per_page=50)
        row = data["items"][0]
        self.assertIn("/ja-only.jpg", row["image_normal"])
        self.assertEqual(row["scryfall_id"], sid_ja)


class TestRevaluation(RedesignTestCase):
    def test_subida(self):
        vid = variant_id(self.conn, self.ids["901"], "nonfoil")
        collection_ops.add_to_collection(self.conn, vid, 1)
        self.conn.execute(
            "UPDATE variants SET price_eur = 1.5 WHERE id = ?", (vid,)
        )
        self.conn.execute(
            "UPDATE collection_items SET price_at_add = 1.0 WHERE variant_id = ?", (vid,)
        )
        row = self.row_for("901")
        self.assertAlmostEqual(row["delta_abs"], 0.5, places=2)
        self.assertAlmostEqual(row["delta_pct"], 50.0, places=1)

    def test_bajada(self):
        vid = variant_id(self.conn, self.ids["902"], "nonfoil")
        collection_ops.add_to_collection(self.conn, vid, 1)
        self.conn.execute("UPDATE variants SET price_eur = 0.5 WHERE id = ?", (vid,))
        self.conn.execute(
            "UPDATE collection_items SET price_at_add = 1.0 WHERE variant_id = ?", (vid,)
        )
        row = self.row_for("902")
        self.assertAlmostEqual(row["delta_abs"], -0.5, places=2)
        self.assertAlmostEqual(row["delta_pct"], -50.0, places=1)

    def test_sin_baseline_no_muestra(self):
        vid = variant_id(self.conn, self.ids["903"], "nonfoil")
        collection_ops.add_to_collection(self.conn, vid, 1)
        self.conn.execute("UPDATE variants SET price_eur = 2.0 WHERE id = ?", (vid,))
        self.conn.execute(
            "UPDATE collection_items SET price_at_add = NULL, purchase_price = NULL "
            "WHERE variant_id = ?",
            (vid,),
        )
        row = self.row_for("903")
        self.assertIsNone(row["delta_abs"])
        self.assertIsNone(row["delta_pct"])

    def test_add_guarda_price_at_add(self):
        vid = variant_id(self.conn, self.ids["904"], "nonfoil")
        self.conn.execute("UPDATE variants SET price_eur = 3.25 WHERE id = ?", (vid,))
        collection_ops.add_to_collection(self.conn, vid, 1)
        row = self.conn.execute(
            "SELECT price_at_add FROM collection_items WHERE variant_id = ?", (vid,)
        ).fetchone()
        self.assertAlmostEqual(row["price_at_add"], 3.25, places=2)


class TestUiRedesign(unittest.TestCase):
    def setUp(self):
        from tests.helpers import ROOT

        self.html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.css = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")

    def test_tarjeta_compacta(self):
        self.assertIn("function compactCard", self.js)
        self.assertIn("mcard-compact", self.css)
        self.assertIn("finish-pills", self.css)
        self.assertIn("pill-finish", self.css)

    def test_imagen_normal_en_rejilla(self):
        self.assertIn('imgUrl(item.scryfall_id, "normal")', self.js)

    def test_indicadores_nf_f(self):
        self.assertIn('pill("nonfoil", "NF", "nf")', self.js)
        self.assertIn('pill("foil", "F", "f")', self.js)

    def test_revalorizacion_etiqueta(self):
        self.assertIn("desde que la añadiste", self.js)
        self.assertIn(".compact-delta.up", self.css)
        self.assertIn(".compact-delta.down", self.css)

    def test_stepper(self):
        self.assertIn("class=\"stepper\"", self.js)
        self.assertIn("Math.max(1, Math.min(maxQty", self.js)
        self.assertIn("::-webkit-inner-spin-button", self.css)

    def test_etched_fuera_de_la_ui(self):
        self.assertNotIn("etched", self.html)

    def test_acciones_de_lista_en_el_modal(self):
        for element in ("group-add-keep", "group-move-out", "group-move-list-btn",
                        "group-remove-from-list", "group-note"):
            self.assertIn(element, self.js)


if __name__ == "__main__":
    unittest.main()
