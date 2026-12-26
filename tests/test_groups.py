# SPDX-License-Identifier: MIT
"""Pruebas de agrupacion por carta logica + acabado y de art cards owned."""

from __future__ import annotations

import unittest

from tests.helpers import DbTestCase

from app import artcards, catalog, collection_ops, groups

CID = "11111111-1111-4111-8111-111111111111"
CID_JA = "11111111-1111-4111-8111-111111111112"
CID_FIC = "11111111-1111-4111-8111-111111111113"
SLD_7001_EN = "c0c0c0c0-3333-4333-8333-000000007001"
SLD_7001_JA = "c0c0c0c0-4444-4444-8444-000000007001"


def variant_id(conn, sid, finish, language="en"):
    row = conn.execute(
        "SELECT id FROM variants WHERE scryfall_id=? AND finish=? AND language=?",
        (sid, finish, language),
    ).fetchone()
    return int(row["id"]) if row else None


def missing_group_keys(conn, **kwargs):
    data = groups.missing_groups(conn, per_page=1000, **kwargs)
    return {i["group_key"] for i in data["items"]}


def missing_finishes(conn, gk, **kwargs):
    data = groups.missing_groups(conn, per_page=1000, **kwargs)
    for item in data["items"]:
        if item["group_key"] == gk:
            return {f["finish"] for f in item["finishes"] if f["missing"]}
    return set()


def owned_finishes(conn, gk):
    data = groups.collection_groups(conn, per_page=1000)
    for item in data["items"]:
        if item["group_key"] == gk:
            return {f["finish"] for f in item["finishes"] if f["owned"] > 0}
    return set()


class GroupsTestCase(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()
        self.gk = groups.group_key(self.conn, variant_id(self.conn, CID, "nonfoil"))


class TestGroupKey(GroupsTestCase):
    def test_traducciones_comparten_grupo(self):
        en = groups.group_key(self.conn, variant_id(self.conn, CID, "nonfoil", "en"))
        ja = groups.group_key(self.conn, variant_id(self.conn, CID_JA, "nonfoil", "ja"))
        self.assertEqual(en, ja)

    def test_impresiones_distintas_no_se_agrupan(self):
        fin = groups.group_key(self.conn, variant_id(self.conn, CID, "nonfoil"))
        fic = groups.group_key(self.conn, variant_id(self.conn, CID_FIC, "nonfoil"))
        self.assertNotEqual(fin, fic)

    def test_tokens_sin_oracle_id_tienen_grupo_estable(self):
        # Hero token (tfin 9) no tiene oracle_id en el fixture.
        vid = variant_id(self.conn, "33333333-3333-4333-8333-333333333331", "nonfoil")
        gk = groups.group_key(self.conn, vid)
        self.assertIsNotNone(gk)
        self.assertIn("tfin|9", gk)


class TestMissingGroups(GroupsTestCase):
    def test_una_entrada_por_grupo_con_ambos_acabados(self):
        keys = missing_group_keys(self.conn)
        self.assertNotIn(self.gk, keys)  # tengo nonfoil y foil

    def test_sin_ninguna_copia_solo_grupos_vacios(self):
        # Grupo "a medias": tengo el nonfoil y me falta el foil.
        collection_ops.remove_variant(self.conn, variant_id(self.conn, CID, "foil", "en"))

        data = groups.missing_groups(self.conn, kind="none", per_page=1000)
        todos = groups.missing_groups(self.conn, per_page=1000)

        for item in data["items"]:
            self.assertEqual(item["owned_total"], 0, item["group_key"])

        a_medias = {i["group_key"] for i in todos["items"] if i["owned_total"] > 0}
        self.assertTrue(a_medias, "el fixture deberia tener faltantes a medias")
        keys = {i["group_key"] for i in data["items"]}
        self.assertFalse(keys & a_medias)
        # "Sin ninguna copia" = todos los faltantes menos los que tienen algo.
        self.assertEqual(keys, {i["group_key"] for i in todos["items"]} - a_medias)

    def test_solo_foil_faltante_aparece_una_vez(self):
        collection_ops.remove_variant(self.conn, variant_id(self.conn, CID, "foil", "en"))
        keys = missing_group_keys(self.conn)
        self.assertIn(self.gk, keys)
        self.assertEqual(missing_finishes(self.conn, self.gk), {"foil"})

    def test_owned_ingles_oculta_todos_los_idiomas(self):
        collection_ops.remove_variant(self.conn, variant_id(self.conn, CID, "foil", "en"))
        data = groups.missing_groups(self.conn, per_page=1000)
        rows = [i for i in data["items"] if i["group_key"] == self.gk]
        self.assertEqual(len(rows), 1)
        self.assertIn("ja", rows[0]["languages"])

    def test_borrar_un_idioma_no_reaparece_si_queda_otro(self):
        nonfoil_en = variant_id(self.conn, CID, "nonfoil", "en")
        nonfoil_ja = variant_id(self.conn, CID_JA, "nonfoil", "ja")

        collection_ops.add_to_collection(self.conn, nonfoil_ja, quantity=1)
        collection_ops.remove_variant(self.conn, nonfoil_en)

        self.assertNotIn("nonfoil", missing_finishes(self.conn, self.gk))

        collection_ops.remove_variant(self.conn, nonfoil_ja)
        self.assertIn("nonfoil", missing_finishes(self.conn, self.gk))

    def test_selector_solo_idiomas_reales(self):
        detail = groups.group_detail(self.conn, self.gk)
        finishes = {f["finish"]: sorted(l["language"] for l in f["languages"]) for f in detail["finishes"]}
        self.assertEqual(finishes["nonfoil"], ["en", "ja"])
        self.assertEqual(finishes["foil"], ["en", "ja"])

    def test_disponibilidad_puede_variar_por_acabado(self):
        catalog.upsert_printing(
            self.conn,
            {
                "id": SLD_7001_EN, "oracle_id": "aaaaaaaa-0000-4000-8000-000000007001",
                "name": "Primogenesis", "set": "sld", "set_name": "Secret Lair Drop",
                "set_type": "box", "collector_number": "7001", "rarity": "rare",
                "layout": "normal", "lang": "en", "finishes": ["foil"],
                "promo": False, "promo_types": ["ffxvi"], "digital": False,
                "prices": {},
            },
        )
        catalog.upsert_printing(
            self.conn,
            {
                "id": SLD_7001_JA, "oracle_id": "aaaaaaaa-0000-4000-8000-000000007001",
                "name": "Primogenesis", "set": "sld", "set_name": "Secret Lair Drop",
                "set_type": "box", "collector_number": "7001", "rarity": "rare",
                "layout": "normal", "lang": "ja", "finishes": ["nonfoil", "foil"],
                "promo": False, "promo_types": ["ffxvi"], "digital": False,
                "prices": {},
            },
        )
        gk = groups.group_key(self.conn, variant_id(self.conn, SLD_7001_EN, "foil"))
        detail = groups.group_detail(self.conn, gk)
        finishes = {f["finish"]: sorted(l["language"] for l in f["languages"]) for f in detail["finishes"]}
        self.assertEqual(finishes["foil"], ["en", "ja"])
        self.assertEqual(finishes["nonfoil"], ["ja"])

    def test_ignorar_y_restaurar_grupo(self):
        collection_ops.remove_variant(self.conn, variant_id(self.conn, CID, "foil", "en"))
        self.assertIn(self.gk, missing_group_keys(self.conn))

        groups.ignore_group(self.conn, self.gk, "foil", "no me interesa")
        self.assertNotIn("foil", missing_finishes(self.conn, self.gk))
        self.assertEqual(groups.list_ignored_groups(self.conn)["total"], 1)

        groups.restore_group(self.conn, self.gk, "foil")
        self.assertIn("foil", missing_finishes(self.conn, self.gk))
        self.assertEqual(groups.list_ignored_groups(self.conn)["total"], 0)

    def test_ignorar_por_variante_afecta_al_grupo(self):
        collection_ops.remove_variant(self.conn, variant_id(self.conn, CID, "foil", "en"))
        groups.ignore_variant(self.conn, variant_id(self.conn, CID_JA, "foil", "ja"))
        self.assertNotIn("foil", missing_finishes(self.conn, self.gk))


class TestCollectionGroups(GroupsTestCase):
    def test_coleccion_agrupa_idiomas(self):
        collection_ops.add_to_collection(self.conn, variant_id(self.conn, CID_JA, "nonfoil", "ja"), 1)
        data = groups.collection_groups(self.conn, per_page=200)
        row = [i for i in data["items"] if i["group_key"] == self.gk][0]
        self.assertEqual(row["quantity"], 3)  # nonfoil en + foil en + nonfoil ja
        self.assertIn("en", row["languages"])
        self.assertIn("ja", row["languages"])
        finishes = {f["finish"]: f["owned"] for f in row["finishes"]}
        self.assertEqual(finishes["nonfoil"], 2)
        self.assertEqual(finishes["foil"], 1)

    def test_coleccion_no_mezcla_impresiones(self):
        data = groups.collection_groups(self.conn, per_page=200)
        keys = {i["group_key"] for i in data["items"]}
        self.assertIn(self.gk, keys)
        self.assertNotIn(groups.group_key(self.conn, variant_id(self.conn, CID_FIC, "nonfoil")), keys)


class TestArtcardsOwned(DbTestCase):
    def setUp(self):
        super().setUp()
        self.load_catalog()
        catalog.sync_artcard_catalog(self.conn)
        artcards.populate_review_from_catalog(self.conn)

    def test_arrancan_como_no_owned(self):
        self.assertEqual(len(artcards.list_artcards(self.conn, owned=False)), 3)
        self.assertEqual(len(artcards.list_artcards(self.conn, owned=True)), 0)

    def test_toggle_en_ambas_direcciones(self):
        row = artcards.list_artcards(self.conn, owned=False)[0]
        artcards.update_artcard(self.conn, row["id"], owned=True)
        self.assertEqual(len(artcards.list_artcards(self.conn, owned=True)), 1)
        self.assertEqual(len(artcards.list_artcards(self.conn, owned=False)), 2)

        artcards.update_artcard(self.conn, row["id"], owned=False)
        self.assertEqual(len(artcards.list_artcards(self.conn, owned=True)), 0)

    def test_no_se_borran_entradas(self):
        before = len(artcards.list_artcards(self.conn))
        row = artcards.list_artcards(self.conn)[0]
        artcards.update_artcard(self.conn, row["id"], owned=True)
        artcards.update_artcard(self.conn, row["id"], owned=False)
        self.assertEqual(len(artcards.list_artcards(self.conn)), before)

    def test_export_incluye_owned(self):
        row = artcards.list_artcards(self.conn)[0]
        artcards.update_artcard(self.conn, row["id"], owned=True)
        text = artcards.export_csv(self.conn)
        self.assertIn("owned", text.splitlines()[0])
        self.assertIn(",1,", text)

    def test_import_zip_preserva_owned(self):
        from app import transfer

        row = artcards.list_artcards(self.conn)[0]
        artcards.update_artcard(self.conn, row["id"], owned=True)
        data = transfer.export_zip(self.conn)

        self.conn.execute("DELETE FROM artcard_review")
        result = transfer.import_zip(self.conn, data, mode="replace")
        self.assertEqual(result["artcards"]["imported"], 3)
        owned = artcards.list_artcards(self.conn, owned=True)
        self.assertEqual(len(owned), 1)
        self.assertEqual(owned[0]["set_code"], row["set_code"])


if __name__ == "__main__":
    unittest.main()
