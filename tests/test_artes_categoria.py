# SPDX-License-Identifier: MIT
"""Artes como categoria en Coleccion/Faltantes e imagenes sin firma de AFIN."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from tests.helpers import DbTestCase

from app import artcards, catalog, config, db, groups
from app.server import Api


def _card(scryfall_id, name, set_code, number, *, lang="en", layout="normal",
          image_uris=None, card_faces=None, is_art_series=0, set_type=None):
    card = {
        "id": scryfall_id, "name": name, "set": set_code,
        "set_name": set_code.upper(), "set_type": set_type or "expansion",
        "collector_number": number, "rarity": "common", "lang": lang,
        "layout": layout, "finishes": ["nonfoil"],
        "is_art_series": is_art_series,
    }
    if image_uris is not None:
        card["image_uris"] = image_uris
    if card_faces is not None:
        card["card_faces"] = card_faces
    return card


def _uris(tag):
    return {
        "small": f"https://img/{tag}/small.jpg",
        "normal": f"https://img/{tag}/normal.jpg",
        "large": f"https://img/{tag}/large.jpg",
        "art_crop": f"https://img/{tag}/art_crop.jpg",
        "art": f"https://img/{tag}/art.webp",
    }


class TestImagenSinFirma(DbTestCase):
    def setUp(self):
        super().setUp()
        # Carta base normal en fin (en) y copia en fic (en): debe preferir fin.
        catalog.upsert_printing(self.conn, _card(
            "base-cid-fin", "Cid, Timeless Artificer", "fin", "10",
            image_uris=_uris("cidfin"),
        ), inclusion_source="set")
        catalog.upsert_printing(self.conn, _card(
            "base-cid-fic", "Cid, Timeless Artificer", "fic", "99",
            image_uris=_uris("cidfic"),
        ), inclusion_source="set")
        # Carta base DFC en fin: solo tiene card_faces (sin image_uris arriba).
        catalog.upsert_printing(self.conn, _card(
            "base-yiaz-fin", "Sidequest: Hunt the Mark // Yiazmat, Ultimate Mark",
            "fin", "7", layout="transform", card_faces=[
                {"name": "Sidequest: Hunt the Mark", "image_uris": _uris("front")},
                {"name": "Yiazmat, Ultimate Mark", "image_uris": _uris("back")},
            ],
        ), inclusion_source="set")
        # Nombre con la base delante: "base // X" usa la cara delantera.
        catalog.upsert_printing(self.conn, _card(
            "base-prefix", "Cid, Timeless Artificer // Cid's Airship",
            "fic", "8", layout="transform", card_faces=[
                {"name": "Cid, Timeless Artificer", "image_uris": _uris("prefixfront")},
                {"name": "Cid's Airship", "image_uris": _uris("prefixback")},
            ],
        ), inclusion_source="set")
        # Carta base sin relacion y art card en otro idioma: no deben usarse.
        catalog.upsert_printing(self.conn, _card(
            "base-other", "Unrelated Card", "fin", "50", image_uris=_uris("other"),
        ), inclusion_source="set")

        # Catalogo auxiliar de artes AFIN: normal (sin firma) y gold (firmada).
        now = db.now_iso()
        for num, name, sid in (
            ("7", "Yiazmat, Ultimate Mark // Yiazmat, Ultimate Mark", "art-yiaz"),
            ("10", "Cid, Timeless Artificer // Cid, Timeless Artificer", "art-cid"),
        ):
            self.conn.execute(
                """INSERT INTO artcard_catalog(set_code, collector_number, name, variant,
                       scryfall_id, image_normal, source, created_at)
                   VALUES('afin', ?, ?, 'normal', ?, ?, 'test', ?)""",
                (num, name, sid, f"https://img/art-{num}/normal/x.jpg", now),
            )
            self.conn.execute(
                """INSERT INTO artcard_catalog(set_code, collector_number, name, variant,
                       scryfall_id, image_normal, source, created_at)
                   VALUES('afin', ?, ?, 'gold_stamped', NULL, ?, 'test', ?)""",
                (num, name, f"https://img/art-{num}-gold/normal/x.jpg", now),
            )
        # Art card AFIC (no debe tocarse).
        self.conn.execute(
            """INSERT INTO artcard_catalog(set_code, collector_number, name, variant,
                   scryfall_id, image_normal, source, created_at)
               VALUES('afic', '1', 'Some Scene', 'normal', 'afic-1', ?, 'test', ?)""",
            ("https://img/afic-1/normal/x.jpg", now),
        )

        self.updated = artcards.resolve_catalog_images(self.conn)

    def _row(self, set_code, number, variant):
        return self.conn.execute(
            """SELECT * FROM artcard_catalog
               WHERE set_code = ? AND collector_number = ? AND variant = ?""",
            (set_code, number, variant),
        ).fetchone()

    def test_prefiere_fin_y_usa_cara_trasera_en_dfc(self):
        self.assertEqual(self.updated, 2)
        row = self._row("afin", "7", "normal")
        self.assertEqual(row["image_art_crop"], "https://img/back/art_crop.jpg")
        self.assertEqual(row["image_art"], "https://img/back/art.webp")
        self.assertEqual(artcards.image_source(self.conn, "afin", "7", "normal"), "scryfall")

    def test_nombre_que_empieza_por_base_usa_cara_delantera(self):
        # Cid tiene match exacto en fin (gana a la impresion con prefijo en fic).
        row = self._row("afin", "10", "normal")
        self.assertEqual(row["image_art_crop"], "https://img/cidfin/art_crop.jpg")

    def test_caras_de_carta_con_prefijo_y_sufijo(self):
        # Carta base "Alpha // Beta" (DFC): el arte "Alpha" -> cara delantera;
        # el arte "Beta" -> cara trasera (usa la cara cuyo nombre coincide).
        catalog.upsert_printing(self.conn, _card(
            "base-alpha-beta", "Alpha // Beta", "misc", "1", layout="transform",
            card_faces=[
                {"name": "Alpha", "image_uris": _uris("alpha")},
                {"name": "Beta", "image_uris": _uris("beta")},
            ],
        ), inclusion_source="set")
        now = db.now_iso()
        for num, art_name in (("1", "Alpha // Alpha"), ("2", "Beta // Beta")):
            self.conn.execute(
                """INSERT INTO artcard_catalog(set_code, collector_number, name, variant,
                       image_normal, source, created_at)
                   VALUES('afin', ?, ?, 'normal', ?, 'test', ?)""",
                (num, art_name, f"https://img/art-x{num}/normal/x.jpg", now),
            )
        self.assertEqual(artcards.resolve_catalog_images(self.conn), 2)
        self.assertEqual(self._row("afin", "1", "normal")["image_art_crop"],
                         "https://img/alpha/art_crop.jpg")
        self.assertEqual(self._row("afin", "2", "normal")["image_art_crop"],
                         "https://img/beta/art_crop.jpg")

    def test_gold_y_afic_conservan_imagen_de_scryfall(self):
        gold = self._row("afin", "7", "gold_stamped")
        self.assertIsNone(gold["image_art_crop"])
        self.assertIsNone(gold["image_art"])
        self.assertEqual(gold["image_normal"], "https://img/art-7-gold/normal/x.jpg")
        self.assertEqual(artcards.image_source(self.conn, "afin", "7", "gold_stamped"), "scryfall")
        afic = self._row("afic", "1", "normal")
        self.assertIsNone(afic["image_art_crop"])
        self.assertEqual(afic["image_normal"], "https://img/afic-1/normal/x.jpg")

    def test_idempotente(self):
        self.assertEqual(artcards.resolve_catalog_images(self.conn), 0)
        self.assertEqual(self.updated, 2)

    def test_urls_por_tamano(self):
        crop = artcards.catalog_image_url(self.conn, "afin", "7", "normal")
        large = artcards.catalog_image_url(self.conn, "afin", "7", "normal", "large")
        small = artcards.catalog_image_url(self.conn, "afin", "7", "normal", "small")
        self.assertEqual(crop, "https://img/art-7/normal/x.jpg")
        self.assertEqual(small, "https://img/art-7/small/x.jpg")
        self.assertEqual(large, "https://img/art-7/large/x.jpg")
        gold = artcards.catalog_image_url(self.conn, "afin", "7", "gold_stamped", "small")
        self.assertEqual(gold, "https://img/art-7-gold/small/x.jpg")
        gold_n = artcards.catalog_image_url(self.conn, "afin", "7", "gold_stamped", "normal")
        self.assertEqual(gold_n, "https://img/art-7-gold/normal/x.jpg")
        gold_l = artcards.catalog_image_url(self.conn, "afin", "7", "gold_stamped", "large")
        self.assertEqual(gold_l, "https://img/art-7-gold/large/x.jpg")

    def test_cache_se_invalida_al_cambiar_la_url(self):
        now = db.now_iso()
        self.conn.execute(
            """INSERT INTO artcard_review(name, set_code, collector_number, variant, source, created_at)
               VALUES('Yiazmat', 'afin', '7', 'normal', 'test', ?)""",
            (now,),
        )
        art_id = self.conn.execute("SELECT MAX(id) AS id FROM artcard_review").fetchone()["id"]
        old_url = artcards.catalog_image_url(self.conn, "afin", "7", "normal")
        config.ensure_dirs()
        # Cache valida de la URL corregida: se sirve sin descargar.
        cache = artcards._cache_path(self.conn, art_id, "normal", "normal", old_url)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(b"crop")
        self.assertEqual(
            artcards.get_artcard_image(self.conn, art_id, allow_download=False), cache
        )
        # Tambien existia la cache antigua (sin hash) con la imagen firmada.
        legacy = artcards._legacy_cache_path(art_id, "normal", "normal")
        legacy.write_bytes(b"signed")
        # Cambia la URL: la cache vieja ya no vale.
        self.conn.execute(
            "UPDATE artcard_catalog SET image_normal = 'https://img/otra/normal.jpg' "
            "WHERE set_code='afin' AND collector_number='7' AND variant='normal'"
        )
        self.assertIsNone(
            artcards.get_artcard_image(self.conn, art_id, allow_download=False)
        )
        self.assertFalse(legacy.exists())

    def test_cardtrader_no_se_pisa_al_resolver_art_crops(self):

        # Una fila con imagen de CardTrader (art card sin firma) manda: no se

        # sustituye por el art_crop de la carta base.

        self.conn.execute(

            "UPDATE artcard_catalog SET image_normal = 'https://www.cardtrader.com/x.jpg', "

            "image_art_crop = NULL, image_art = NULL, "

            "source = 'cardtrader:art_series' WHERE set_code='afin' "

            "AND collector_number='7' AND variant='normal'"

        )

        artcards.resolve_catalog_images(self.conn)

        row = self._row("afin", "7", "normal")

        self.assertIsNone(row["image_art_crop"])

        self.assertEqual(

            artcards.catalog_image_url(self.conn, "afin", "7", "normal"),

            "https://www.cardtrader.com/x.jpg",

        )

        self.assertEqual(

            artcards.image_source(self.conn, "afin", "7", "normal"), "cardtrader"

        )

    def test_endpoint_imagen_y_detalle_con_art_crop(self):
        artcards.populate_review_from_catalog(self.conn)
        row = self.conn.execute(
            "SELECT id FROM artcard_review WHERE set_code='afin' AND collector_number='7' AND variant='normal'"
        ).fetchone()
        api = Api(
            db_path=Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]),
            settings={"allow_image_download": False, "scryfall_user_agent": "test"},
        )
        status, payload, _ = api.handle("GET", f"/api/artcards/{row['id']}", {}, {})
        self.assertEqual(status, 200)
        self.assertEqual(payload["image_source"], "scryfall")
        self.assertTrue(payload["has_image"])


class TestCategoriaArtes(DbTestCase):
    def setUp(self):
        super().setUp()
        now = db.now_iso()
        self.ids = {}
        specs = [
            ("afin", "7", "Yiazmat, Ultimate Mark // Yiazmat, Ultimate Mark", "normal", 1),
            ("afin", "10", "Cid, Timeless Artificer // Cid, Timeless Artificer", "normal", 0),
            ("afin", "7", "Yiazmat, Ultimate Mark // Yiazmat, Ultimate Mark", "gold_stamped", 1),
            ("afin", "10", "Cid, Timeless Artificer // Cid, Timeless Artificer", "gold_stamped", 0),
            ("afic", "1", "Some Scene", "normal", 1),
        ]
        for set_code, num, name, variant, owned in specs:
            cur = self.conn.execute(
                """INSERT INTO artcard_review(name, set_code, collector_number, variant, owned,
                       quantity, signed_gold, source, created_at)
                   VALUES(?, ?, ?, ?, ?, 1, ?, 'test', ?)""",
                (name, set_code, num, variant, owned, 1 if variant == "gold_stamped" else 0, now),
            )
            self.ids[(set_code, num, variant)] = cur.lastrowid
        # Precio via impresion art_series del catalogo principal.
        self.conn.execute(
            """INSERT INTO printings(scryfall_id, name, set_code, collector_number, lang,
                   is_art_series, source, image_normal)
               VALUES('art-src-7', 'Yiazmat art', 'afin', '7', 'en', 1, 'scryfall', 'https://img/x/normal.jpg')"""
        )
        self.conn.execute(
            """INSERT INTO variants(scryfall_id, finish, language, price_eur)
               VALUES('art-src-7', 'nonfoil', 'en', 1.5)"""
        )
        # Normal de Yiazmat hereda precio de la impresion art_series.
        self.conn.execute(
            "UPDATE artcard_review SET scryfall_id = 'art-src-7' WHERE id = ?",
            (self.ids[("afin", "7", "normal")],),
        )

    def test_coleccion_solo_owned_y_faltantes_solo_no_owned(self):
        col = groups.collection_groups(self.conn, kind="art", per_page=100)
        miss = groups.missing_groups(self.conn, kind="art", per_page=100)
        self.assertEqual({i["artcard_id"] for i in col["items"]}, {
            self.ids[("afin", "7", "normal")],
            self.ids[("afin", "7", "gold_stamped")],
            self.ids[("afic", "1", "normal")],
        })
        self.assertEqual({i["artcard_id"] for i in miss["items"]}, {
            self.ids[("afin", "10", "normal")],
            self.ids[("afin", "10", "gold_stamped")],
        })
        self.assertTrue(all(i["kind"] == "art" for i in col["items"] + miss["items"]))
        self.assertEqual(col["total"], 3)
        self.assertEqual(miss["total"], 2)

    def test_kind_art_gold_solo_doradas(self):
        col = groups.collection_groups(self.conn, kind="art_gold", per_page=100)
        miss = groups.missing_groups(self.conn, kind="art_gold", per_page=100)
        self.assertEqual([i["artcard_id"] for i in col["items"]],
                         [self.ids[("afin", "7", "gold_stamped")]])
        self.assertEqual([i["artcard_id"] for i in miss["items"]],
                         [self.ids[("afin", "10", "gold_stamped")]])
        self.assertTrue(all(i["variant"] == "gold_stamped" for i in col["items"] + miss["items"]))

    def test_busqueda_set_y_orden(self):
        res = groups.collection_groups(self.conn, kind="art", q="Yiazmat", per_page=100)
        self.assertEqual(res["total"], 2)
        res = groups.collection_groups(self.conn, kind="art", set_code="AFIC", per_page=100)
        self.assertEqual(res["total"], 1)
        res = groups.missing_groups(self.conn, kind="art", set_code="afic", per_page=100)
        self.assertEqual(res["total"], 0)
        ordered = groups.collection_groups(self.conn, kind="art", sort="set", per_page=100)
        self.assertEqual(ordered["items"][0]["set_code"], "afic")
        priced = groups.collection_groups(self.conn, kind="art", per_page=100)
        normal = [i for i in priced["items"] if i["artcard_id"] == self.ids[("afin", "7", "normal")]][0]
        self.assertEqual(normal["price_eur"], 1.5)

    def test_art_gold_tambien_en_missing_con_owned_0(self):
        # Al marcar como en coleccion sale de faltantes y entra en coleccion.
        artcards.update_artcard(self.conn, self.ids[("afin", "10", "gold_stamped")], owned=1)
        col = groups.collection_groups(self.conn, kind="art_gold", per_page=100)
        miss = groups.missing_groups(self.conn, kind="art_gold", per_page=100)
        self.assertEqual(len(col["items"]), 2)
        self.assertEqual(len(miss["items"]), 0)

    def test_api_collection_missing_y_owned(self):
        api = Api(
            db_path=Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]),
            settings={"allow_image_download": False, "scryfall_user_agent": "test"},
        )
        status, payload, _ = api.handle("GET", "/api/collection", {"kind": "art", "per_page": "100"}, {})
        self.assertEqual(status, 200)
        self.assertEqual(payload["total"], 3)
        self.assertEqual(payload["items"][0]["kind"], "art")
        status, payload, _ = api.handle("GET", "/api/missing", {"kind": "art_gold"}, {})
        self.assertEqual(status, 200)
        self.assertEqual(payload["total"], 1)
        art_id = self.ids[("afin", "10", "gold_stamped")]
        status, payload, _ = api.handle(
            "POST", f"/api/artcards/{art_id}/owned", {}, {"owned": True}
        )
        self.assertEqual(status, 200)
        status, payload, _ = api.handle("GET", "/api/missing", {"kind": "art_gold"}, {})
        self.assertEqual(payload["total"], 0)


class TestIllustrationMatch(DbTestCase):
    """El emparejamiento por illustration_id evita confusiones de nombre."""

    def test_usa_illustration_id_y_no_el_nombre(self):
        # Dos cartas con el MISMO nombre: la buena es la que comparte el ID de
        # ilustracion con la art card, aunque la otra tenga numero menor.
        wrong = _card(
            "base-wrong", "Summon: Bahamut", "fin", "1",
            image_uris=_uris("wrong"),
        )
        wrong["illustration_id"] = "id-otro"
        right = _card(
            "base-right", "Summon: Bahamut", "fin", "356",
            image_uris=_uris("right"),
        )
        right["illustration_id"] = "id-bueno"
        right["type_line"] = "Enchantment Creature — Saga Dragon"
        catalog.upsert_printing(self.conn, wrong, inclusion_source="set")
        catalog.upsert_printing(self.conn, right, inclusion_source="set")

        art = _card(
            "art-37", "Summon: Bahamut // Summon: Bahamut", "afin", "37",
            is_art_series=1, card_faces=[
                {"name": "Summon: Bahamut", "illustration_id": "id-bueno"},
                {"name": "Summon: Bahamut", "illustration_id": "id-otro-2"},
            ],
        )
        catalog.upsert_printing(self.conn, art, inclusion_source="set")
        self.conn.execute(
            """INSERT INTO artcard_catalog(set_code, collector_number, name, variant,
                   scryfall_id, image_normal, source, created_at)
               VALUES('afin', '37', 'Summon: Bahamut // Summon: Bahamut', 'normal',
                      'art-37', 'https://img/art-37/normal/x.jpg', 'test', ?)""",
            (db.now_iso(),),
        )
        self.assertEqual(artcards.resolve_catalog_images(self.conn), 1)
        row = self.conn.execute(
            """SELECT image_art_crop, image_crop_bottom FROM artcard_catalog
               WHERE set_code='afin' AND collector_number='37' AND variant='normal'"""
        ).fetchone()
        self.assertEqual(row["image_art_crop"], "https://img/right/art_crop.jpg")
        self.assertEqual(row["image_crop_bottom"], 1)  # Saga: recortar 10% inferior
        self.assertTrue(artcards.image_crop_bottom(self.conn, "afin", "37", "normal"))

    def test_sin_illustration_id_cae_al_nombre(self):
        base = _card("base-name", "Cid, Timeless Artificer", "fin", "10",
                     image_uris=_uris("cid"))
        catalog.upsert_printing(self.conn, base, inclusion_source="set")
        art = _card("art-cid", "Cid, Timeless Artificer // Cid, Timeless Artificer",
                    "afin", "10", is_art_series=1)
        catalog.upsert_printing(self.conn, art, inclusion_source="set")
        self.conn.execute(
            """INSERT INTO artcard_catalog(set_code, collector_number, name, variant,
                   scryfall_id, image_normal, source, created_at)
               VALUES('afin', '10', 'Cid, Timeless Artificer // Cid, Timeless Artificer',
                      'normal', 'art-cid', 'https://img/art-cid/normal/x.jpg', 'test', ?)""",
            (db.now_iso(),),
        )
        self.assertEqual(artcards.resolve_catalog_images(self.conn), 1)
        row = self.conn.execute(
            """SELECT image_art_crop, image_crop_bottom FROM artcard_catalog
               WHERE set_code='afin' AND collector_number='10' AND variant='normal'"""
        ).fetchone()
        self.assertEqual(row["image_art_crop"], "https://img/cid/art_crop.jpg")
        self.assertEqual(row["image_crop_bottom"], 0)


class TestTodoIncluyeArtes(DbTestCase):
    """La categoria "Todo" (sin kind) mezcla cartas y artes en la misma lista."""

    def setUp(self):
        super().setUp()
        self.prepare()

    def _totales(self, fn):
        todo = fn(self.conn, per_page=100000, include_art=True)
        cartas = fn(self.conn, kind="card", per_page=100000)
        tokens = fn(self.conn, kind="token", per_page=100000)
        emblemas = fn(self.conn, kind="emblem", per_page=100000)
        artes = fn(self.conn, kind="art", per_page=100000)
        return todo, cartas, tokens, emblemas, artes

    def test_coleccion_todo_incluye_artes(self):
        # El fixture no trae artes en coleccion: se marca una para la prueba.
        pendientes = groups.missing_groups(self.conn, kind="art", per_page=100000)
        self.assertGreater(pendientes["total"], 0)
        artcards.update_artcard(
            self.conn, pendientes["items"][0]["artcard_id"], owned=1
        )
        todo, cartas, tokens, emblemas, artes = self._totales(groups.collection_groups)
        self.assertGreater(artes["total"], 0, "el fixture debe tener artes en coleccion")
        self.assertTrue(any(i.get("kind") == "art" for i in todo["items"]))
        self.assertEqual(
            todo["total"],
            cartas["total"] + tokens["total"] + emblemas["total"] + artes["total"],
        )
        self.assertEqual(
            sum(1 for i in todo["items"] if i.get("kind") == "art"), artes["total"]
        )

    def test_faltantes_todo_incluye_artes(self):
        todo, cartas, tokens, emblemas, artes = self._totales(groups.missing_groups)
        self.assertGreater(artes["total"], 0, "el fixture debe tener artes pendientes")
        self.assertTrue(any(i.get("kind") == "art" for i in todo["items"]))
        self.assertEqual(
            todo["total"],
            cartas["total"] + tokens["total"] + emblemas["total"] + artes["total"],
        )

    def test_sin_el_flag_la_lista_sigue_siendo_solo_cartas(self):
        # El resto de la app (resumen, exportaciones, comparador) no cambia.
        sin = groups.collection_groups(self.conn, per_page=100000)
        self.assertFalse(any(i.get("kind") == "art" for i in sin["items"]))
        sin_miss = groups.missing_groups(self.conn, per_page=100000)
        self.assertFalse(any(i.get("kind") == "art" for i in sin_miss["items"]))

    def test_filtro_solo_de_cartas_excluye_artes(self):
        # Las artes no tienen acabado, idioma, rareza, color, tipo ni coste: con
        # cualquiera de esos filtros no deben colarse en "Todo".
        foil = groups.collection_groups(self.conn, finish="foil", per_page=100000)
        self.assertFalse(any(i.get("kind") == "art" for i in foil["items"]))
        en = groups.missing_groups(self.conn, language="en", per_page=100000)
        self.assertFalse(any(i.get("kind") == "art" for i in en["items"]))
        comun = groups.missing_groups(self.conn, rarity="common", per_page=100000)
        self.assertFalse(any(i.get("kind") == "art" for i in comun["items"]))

    def test_paginacion_mezclada_sin_repetir(self):
        page1 = groups.collection_groups(self.conn, per_page=5, page=1)
        page2 = groups.collection_groups(self.conn, per_page=5, page=2)
        keys1 = [i["group_key"] for i in page1["items"]]
        keys2 = [i["group_key"] for i in page2["items"]]
        self.assertEqual(len(keys1), 5)
        self.assertFalse(set(keys1) & set(keys2))
        self.assertEqual(page1["total"], page2["total"])
        # Orden por nombre: la lista mezclada va ordenada de verdad.
        nombres = [str(i.get("name") or "").lower() for i in page1["items"]]
        self.assertEqual(nombres, sorted(nombres))


if __name__ == "__main__":
    unittest.main()
