# SPDX-License-Identifier: MIT
"""Pruebas de la ficha de detalle (API, caras, imagen trasera y UI estatica)."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from tests.helpers import DbTestCase

from app import catalog, collection, config, images
from app.server import Api

CID = "11111111-1111-4111-8111-111111111111"
TERRA = "22222222-2222-4222-8222-222222222221"
DFC = "dddddddd-1111-4111-8111-00000000dfc1"


def dfc_card() -> dict:
    return {
        "id": DFC,
        "oracle_id": "aaaaaaaa-0000-4000-8000-0000000000df",
        "name": "Front Face // Back Face",
        "set": "fin",
        "set_name": "Final Fantasy",
        "set_type": "expansion",
        "collector_number": "999",
        "rarity": "rare",
        "layout": "transform",
        "lang": "en",
        "finishes": ["nonfoil"],
        "type_line": "Creature // Creature",
        "promo": False,
        "promo_types": [],
        "digital": False,
        "released_at": "2025-06-13",
        "card_faces": [
            {
                "name": "Front Face",
                "type_line": "Creature — Human",
                "oracle_text": "Front text",
                "image_uris": {
                    "small": "https://example.test/front-small.jpg",
                    "normal": "https://example.test/front-normal.jpg",
                    "large": "https://example.test/front-large.jpg",
                },
            },
            {
                "name": "Back Face",
                "type_line": "Creature — Spirit",
                "oracle_text": "Back text",
                "image_uris": {
                    "small": "https://example.test/back-small.jpg",
                    "normal": "https://example.test/back-normal.jpg",
                    "large": "https://example.test/back-large.jpg",
                },
            },
        ],
        "prices": {"eur": "3.00", "eur_foil": None, "eur_etched": None},
    }


class TestCardDetail(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()

    def test_ficha_de_carta_de_la_coleccion(self):
        data = collection.card_detail(self.conn, CID)
        self.assertIsNotNone(data)
        self.assertEqual(data["name"], "Cid, Timeless Artificer")
        self.assertEqual(data["set_code"], "fin")
        self.assertEqual(data["collector_number"], "216")
        self.assertEqual(data["rarity"], "uncommon")
        self.assertTrue(data["in_collection"])
        self.assertEqual(data["owned_units"], 2)  # nonfoil + foil
        self.assertGreater(len(data["variants"]), 0)

    def test_ficha_incluye_precio_y_fecha(self):
        data = collection.card_detail(self.conn, CID)
        nonfoil = [v for v in data["variants"] if v["finish"] == "nonfoil"][0]
        self.assertEqual(nonfoil["price_eur"], 7.27)
        self.assertIsNotNone(nonfoil["price_synced_at"])
        self.assertFalse(nonfoil["price_nd"])

    def test_ficha_de_carta_sin_precio_marca_nd(self):
        data = collection.card_detail(self.conn, "44444444-4444-4444-8444-444444444442")
        self.assertTrue(data["price_nd"])

    def test_ficha_de_carta_no_poseida(self):
        data = collection.card_detail(self.conn, "11111111-1111-4111-8111-111111111113")
        self.assertFalse(data["in_collection"])
        self.assertEqual(data["owned_units"], 0)

    def test_carta_inexistente_devuelve_none(self):
        self.assertIsNone(collection.card_detail(self.conn, "00000000-0000-4000-8000-000000000000"))

    def test_carta_de_doble_cara_devuelve_las_dos(self):
        catalog.upsert_printing(self.conn, dfc_card())
        data = collection.card_detail(self.conn, DFC)
        self.assertEqual(len(data["faces"]), 2)
        self.assertEqual(data["faces"][0]["name"], "Front Face")
        self.assertEqual(data["faces"][1]["name"], "Back Face")
        self.assertIn("back-large", data["faces"][1]["image_large"])

    def test_imagen_trasera_sale_del_raw_json(self):
        catalog.upsert_printing(self.conn, dfc_card())
        self.assertEqual(
            images.image_url(self.conn, DFC, "large", "back"),
            "https://example.test/back-large.jpg",
        )
        self.assertEqual(
            images.image_url(self.conn, DFC, "large", "front"),
            "https://example.test/front-large.jpg",
        )

    def test_carta_de_una_cara_no_tiene_trasera(self):
        self.assertIsNone(images.image_url(self.conn, CID, "large", "back"))

    def test_cache_de_la_trasera_usa_sufijo(self):
        path = images.cache_path(DFC, "large", "back")
        self.assertIn("_back", path.name)
        self.assertNotEqual(path, images.cache_path(DFC, "large", "front"))


class TestCardDetailApi(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()
        self.api = Api(db_path=Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]))

    def test_endpoint_devuelve_la_ficha(self):
        status, payload, _ = self.api.handle("GET", f"/api/card/{CID}", {}, {})
        self.assertEqual(status, 200)
        self.assertEqual(payload["scryfall_id"], CID)
        self.assertIn("faces", payload)
        self.assertIn("variants", payload)

    def test_endpoint_404(self):
        status, payload, _ = self.api.handle(
            "GET", "/api/card/00000000-0000-4000-8000-000000000000", {}, {}
        )
        self.assertEqual(status, 404)
        self.assertIn("error", payload)

    def test_imagen_face_invalida(self):
        status, _, _ = self.api.handle(
            "GET", f"/api/image/{CID}", {"size": "large", "face": "trasera"}, {}
        )
        self.assertEqual(status, 400)


class TestModalEstatico(unittest.TestCase):
    """Comprobaciones estaticas de la UI (sin navegador)."""

    def setUp(self):
        self.html = (config.WEB_DIR / "index.html").read_text(encoding="utf-8")
        self.js = (config.WEB_DIR / "app.js").read_text(encoding="utf-8")
        self.css = (config.WEB_DIR / "styles.css").read_text(encoding="utf-8")

    def test_dialog_semantico(self):
        self.assertIn('<dialog id="card-modal"', self.html)
        self.assertIn('aria-labelledby="card-modal-title"', self.html)
        self.assertIn('aria-label="Cerrar ficha"', self.html)

    def test_funciones_del_visor(self):
        for name in ("openCard", "renderCard", "imgTag"):
            self.assertIn(f"function {name}", self.js)
        self.assertIn("showModal()", self.js)
        self.assertIn("dialog.close()", self.js)

    def test_cierre_por_fondo_y_escape(self):
        self.assertIn("getBoundingClientRect", self.js)  # clic en backdrop
        self.assertIn('addEventListener("close"', self.js)  # Escape dispara close
        self.assertIn("lastFocused.focus()", self.js)

    def test_fallback_de_imagen(self):
        self.assertIn("data-fallback", self.js)
        self.assertIn("size=large", self.js)
        self.assertIn("size=normal", self.js)
        self.assertIn("Imagen no disponible", self.js)

    def test_no_abre_modal_desde_botones_internos(self):
        self.assertIn('closest("button, a, input, select, textarea")', self.js)

    def test_estilos_responsive(self):
        self.assertIn(".card-modal", self.css)
        self.assertIn("@media (max-width: 760px)", self.css)
        self.assertIn("::backdrop", self.css)

    def test_ids_sin_duplicados(self):
        ids = re.findall(r'id="([^"]+)"', self.html)
        self.assertEqual(len(ids), len(set(ids)))

    def test_todos_los_getelementbyid_existen(self):
        ids = set(re.findall(r'id="([^"]+)"', self.html))
        # Algunos IDs se generan dinamicamente en el HTML del visor (app.js).
        dynamic = set(re.findall(r'id="([^"]+)"', self.js))
        used = set(re.findall(r'getElementById\("([^"]+)"\)', self.js))
        self.assertEqual(sorted(used - ids - dynamic), [])


if __name__ == "__main__":
    unittest.main()
