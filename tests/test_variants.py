# SPDX-License-Identifier: MIT
"""Pruebas de la clave logica de variante (impresion + acabado + idioma)."""

from __future__ import annotations

import unittest

from tests.helpers import ROOT  # noqa: F401  (ajusta sys.path)

from app.variants import (
    finishes_from_scryfall,
    normalize_finish,
    normalize_language,
    price_for_finish,
    variant_key,
)


class TestFinishNormalization(unittest.TestCase):
    def test_manabox_normal_es_nonfoil(self):
        self.assertEqual(normalize_finish("normal"), "nonfoil")

    def test_alias_de_otros_gestores_nonfoil(self):
        for alias in ("non foil", "non-foil", "regular", "NF", "nf", "false", "0", "no", "nofoil"):
            self.assertEqual(normalize_finish(alias), "nonfoil", alias)

    def test_alias_de_otros_gestores_foil(self):
        for alias in ("true", "1", "yes", "si", "sí"):
            self.assertEqual(normalize_finish(alias), "foil", alias)

    def test_canonicos_intactos(self):
        self.assertEqual(normalize_finish("nonfoil"), "nonfoil")
        self.assertEqual(normalize_finish("foil"), "foil")
        self.assertEqual(normalize_finish("etched"), "etched")
        self.assertEqual(normalize_finish("etched foil"), "etched")

    def test_foil_y_etched(self):
        self.assertEqual(normalize_finish("foil"), "foil")
        self.assertEqual(normalize_finish("etched"), "etched")

    def test_acabado_desconocido_falla(self):
        with self.assertRaises(ValueError):
            normalize_finish("holo")


class TestLanguageNormalization(unittest.TestCase):
    def test_jp_es_ja(self):
        self.assertEqual(normalize_language("jp"), "ja")

    def test_mayusculas(self):
        self.assertEqual(normalize_language("EN"), "en")

    def test_vacio_es_ingles(self):
        self.assertEqual(normalize_language(""), "en")
        self.assertEqual(normalize_language(None), "en")


class TestVariantKey(unittest.TestCase):
    def test_misma_impresion_normal_y_foil_son_distintas(self):
        sid = "11111111-1111-4111-8111-111111111111"
        normal = variant_key(sid, "normal", "en")
        foil = variant_key(sid, "foil", "en")
        self.assertNotEqual(normal, foil)
        self.assertEqual(normal, f"{sid}|nonfoil|en")

    def test_mismo_idioma_distinto_no_colisiona(self):
        sid = "11111111-1111-4111-8111-111111111111"
        self.assertNotEqual(variant_key(sid, "foil", "en"), variant_key(sid, "foil", "ja"))

    def test_sin_scryfall_id_falla(self):
        with self.assertRaises(ValueError):
            variant_key("", "foil", "en")


class TestScryfallHelpers(unittest.TestCase):
    def test_finishes_desde_carta(self):
        self.assertEqual(
            finishes_from_scryfall({"finishes": ["nonfoil", "etched"]}),
            ["nonfoil", "etched"],
        )

    def test_finishes_legacy_con_booleanos(self):
        self.assertEqual(
            finishes_from_scryfall({"nonfoil": True, "foil": True}), ["nonfoil", "foil"]
        )

    def test_precio_por_acabado(self):
        prices = {"eur": "1.50", "eur_foil": "2.50", "eur_etched": None}
        self.assertEqual(price_for_finish(prices, "nonfoil"), 1.5)
        self.assertEqual(price_for_finish(prices, "foil"), 2.5)
        self.assertIsNone(price_for_finish(prices, "etched"))
        self.assertIsNone(price_for_finish(None, "nonfoil"))


if __name__ == "__main__":
    unittest.main()
