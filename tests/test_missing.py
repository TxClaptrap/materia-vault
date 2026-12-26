# SPDX-License-Identifier: MIT
"""Pruebas del calculo de faltantes por variante.

Cubre los casos exigidos:
  * misma impresion en normal y foil
  * carta exclusiva en japones
  * varias impresiones del mismo nombre
  * cantidades mayores que uno
  * tokens y emblemas
  * art cards fuera de faltantes
"""

from __future__ import annotations

import unittest

from tests.helpers import DbTestCase

from app import artcards, collection

CID_EN = "11111111-1111-4111-8111-111111111111"
CID_JA = "11111111-1111-4111-8111-111111111112"
CID_FIC = "11111111-1111-4111-8111-111111111113"
TERRA = "22222222-2222-4222-8222-222222222221"
HERO_TOKEN = "33333333-3333-4333-8333-333333333331"
EMBLEM = "33333333-3333-4333-8333-333333333332"
CLOUD_EN = "44444444-4444-4444-8444-444444444441"
CLOUD_JA = "44444444-4444-4444-8444-444444444442"
DOJ_SLD = "55555555-5555-4555-8555-555555555551"
ASTRO_AFIN = "66666666-6666-4666-8666-666666666661"
AMARANT_AFIC = "66666666-6666-4666-8666-666666666662"
ULTIMA = "77777777-7777-4777-8777-777777777771"
KRRIK = "88888888-8888-4888-8888-888888888881"


class TestMissing(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()

    def missing_keys(self, **kwargs):
        data = collection.missing_page(self.conn, per_page=500, **kwargs)
        return {(i["scryfall_id"], i["finish"], i["language"]) for i in data["items"]}

    # 1) misma impresion normal y foil -------------------------------------
    def test_misma_impresion_normal_y_foil_son_variantes_distintas(self):
        rows = self.conn.execute(
            """SELECT v.finish FROM collection_items ci
               JOIN variants v ON v.id = ci.variant_id
               WHERE v.scryfall_id = ? ORDER BY v.finish""",
            (CID_EN,),
        ).fetchall()
        self.assertEqual([r["finish"] for r in rows], ["foil", "nonfoil"])
        keys = self.missing_keys()
        self.assertNotIn((CID_EN, "nonfoil", "en"), keys)
        self.assertNotIn((CID_EN, "foil", "en"), keys)

    def test_quitar_el_foil_lo_devuelve_a_faltantes(self):
        self.conn.execute(
            """DELETE FROM collection_items WHERE variant_id IN (
                   SELECT id FROM variants
                   WHERE scryfall_id=? AND finish='foil' AND language='en')""",
            (CID_EN,),
        )
        keys = self.missing_keys()
        self.assertIn((CID_EN, "foil", "en"), keys)
        self.assertNotIn((CID_EN, "nonfoil", "en"), keys)

    # 2) carta exclusiva en japones ----------------------------------------
    def test_carta_exclusiva_en_japones_aparece_como_faltante(self):
        keys = self.missing_keys()
        self.assertIn((CLOUD_JA, "foil", "ja"), keys)
        # la version inglesa si la tengo
        self.assertNotIn((CLOUD_EN, "foil", "en"), keys)

    def test_filtro_por_idioma_japones(self):
        data = collection.missing_page(self.conn, language="ja", per_page=500)
        self.assertTrue(data["items"])
        self.assertTrue(all(i["language"] == "ja" for i in data["items"]))
        self.assertIn(CLOUD_JA, {i["scryfall_id"] for i in data["items"]})

    # 3) varias impresiones del mismo nombre --------------------------------
    def test_varias_impresiones_del_mismo_nombre(self):
        keys = self.missing_keys()
        # Tengo FIN 216 (nonfoil) pero no la impresion FIC 100
        self.assertIn((CID_FIC, "nonfoil", "en"), keys)
        self.assertIn((CID_FIC, "foil", "en"), keys)
        rows = self.conn.execute(
            "SELECT COUNT(*) AS n FROM printings WHERE name = 'Cid, Timeless Artificer'"
        ).fetchone()["n"]
        self.assertGreaterEqual(rows, 3)

    # 4) cantidades mayores que uno ----------------------------------------
    def test_cantidad_mayor_que_uno_cubre_el_objetivo(self):
        keys = self.missing_keys(target_quantity=1)
        self.assertNotIn((TERRA, "nonfoil", "en"), keys)

    def test_cantidad_mayor_que_uno_no_cubre_objetivo_mayor(self):
        keys = self.missing_keys(target_quantity=4)
        self.assertIn((TERRA, "nonfoil", "en"), keys)

    def test_la_cantidad_no_duplica_variantes(self):
        rows = self.conn.execute(
            """SELECT SUM(quantity) AS q FROM collection_items ci
               JOIN variants v ON v.id = ci.variant_id
               WHERE v.scryfall_id = ?""",
            (TERRA,),
        ).fetchone()
        self.assertEqual(rows["q"], 3)
        count = self.conn.execute(
            "SELECT COUNT(*) AS n FROM variants WHERE scryfall_id = ?", (TERRA,)
        ).fetchone()["n"]
        self.assertEqual(count, 2)  # nonfoil + foil

    # 5) tokens y emblemas -------------------------------------------------
    def test_emblema_aparece_como_faltante(self):
        keys = self.missing_keys()
        self.assertIn((EMBLEM, "nonfoil", "en"), keys)

    def test_token_poseido_no_falta_pero_su_foil_si(self):
        keys = self.missing_keys()
        self.assertNotIn((HERO_TOKEN, "nonfoil", "en"), keys)
        self.assertIn((HERO_TOKEN, "foil", "en"), keys)

    def test_filtro_solo_tokens(self):
        data = collection.missing_page(self.conn, kind="token", per_page=500)
        self.assertTrue(all(i["is_token"] == 1 for i in data["items"]))

    def test_filtro_solo_emblemas(self):
        data = collection.missing_page(self.conn, kind="emblem", per_page=500)
        self.assertEqual({i["scryfall_id"] for i in data["items"]}, {EMBLEM})

    # 6) art cards fuera de faltantes --------------------------------------
    def test_art_cards_no_estan_en_faltantes(self):
        keys = self.missing_keys()
        self.assertNotIn((ASTRO_AFIN, "nonfoil", "en"), keys)
        self.assertNotIn((AMARANT_AFIC, "nonfoil", "en"), keys)

    def test_art_card_del_csv_va_a_revision_y_no_cuenta_como_poseida(self):
        owned = self.conn.execute(
            """SELECT COALESCE(SUM(quantity),0) AS q FROM collection_items
               WHERE counts_as_owned = 1"""
        ).fetchone()["q"]
        # 1 + 1 + 3 + 1 + 1 + 1 + 2 = 10 (la art card queda fuera)
        self.assertEqual(owned, 10)
        pending = artcards.list_artcards(self.conn, status="pending")
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["set_code"], "afin")
        self.assertEqual(pending[0]["variant"], "normal")

    # 7) acabado etched ----------------------------------------------------
    def test_acabado_etched_cuenta_aparte(self):
        keys = self.missing_keys()
        self.assertIn((ULTIMA, "nonfoil", "en"), keys)
        self.assertIn((ULTIMA, "etched", "en"), keys)

    # 8) coherencia general ------------------------------------------------
    def test_faltantes_solo_de_impresiones_del_catalogo(self):
        data = collection.missing_page(self.conn, per_page=500)
        for item in data["items"]:
            self.assertEqual(item["owned"], 0)
            self.assertFalse(item["is_art_series"])

    def test_contador_coincide_con_la_lista(self):
        total = collection.count_missing(self.conn, target_quantity=1)
        data = collection.missing_page(self.conn, per_page=1)
        self.assertEqual(total, data["total"])

    def test_krrik_foil_poseido_x2_falta_el_nonfoil(self):
        keys = self.missing_keys()
        self.assertNotIn((KRRIK, "foil", "en"), keys)
        self.assertIn((KRRIK, "nonfoil", "en"), keys)


if __name__ == "__main__":
    unittest.main()
