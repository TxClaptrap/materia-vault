# SPDX-License-Identifier: MIT
"""Descarga completa de imagenes para dejar la app 100% offline."""

from __future__ import annotations

import unittest
from pathlib import Path

from tests.helpers import DbTestCase

from app import images
from app.server import Api


class TestDescargaCompleta(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()

    def test_recoge_cartas_y_artes(self):
        card_ids, art_ids = images._collect_targets(self.conn)
        self.assertTrue(card_ids, "deberia haber cartas en la coleccion")
        self.assertTrue(art_ids, "deberia haber artes")
        self.assertTrue(all(isinstance(sid, str) and sid for sid in card_ids))
        self.assertTrue(all(isinstance(aid, int) for aid in art_ids))
        # Sin duplicados.
        self.assertEqual(len(card_ids), len(set(card_ids)))
        self.assertEqual(len(art_ids), len(set(art_ids)))

    def test_estado_inicial_parado(self):
        state = images.download_all_status()
        self.assertFalse(state["running"])
        self.assertEqual(state["total"], 0)
        self.assertIn("failed", state)

    def test_endpoint_desactivado_devuelve_400(self):
        api = Api(
            db_path=Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]),
            settings={"allow_image_download": False, "scryfall_user_agent": "test"},
        )
        status, payload, _ = api.handle("POST", "/api/images/download-all", {}, {})
        self.assertEqual(status, 400)
        self.assertIn("desactivadas", payload["error"].lower())

    def test_endpoint_estado(self):
        api = Api(
            db_path=Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]),
            settings={"allow_image_download": False, "scryfall_user_agent": "test"},
        )
        status, payload, _ = api.handle("GET", "/api/images/download-all", {}, {})
        self.assertEqual(status, 200)
        self.assertFalse(payload["running"])

    def test_iconos_de_set_se_cachean(self):
        from app import config, images

        self.conn.execute(
            "INSERT OR REPLACE INTO sets(code, name, icon_svg_uri) VALUES(?,?,?)",
            ("fin", "Final Fantasy", "https://svgs.scryfall.io/sets/fin.svg"),
        )
        self.conn.commit()
        calls = []
        original = images._download_bytes

        def fake_download(url, user_agent):
            calls.append(url)
            return b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"

        images._download_bytes = fake_download
        try:
            saved = images.ensure_set_icons(self.conn, "test")
            self.assertGreaterEqual(saved, 1)
            self.assertTrue((config.icon_cache_dir() / "fin.svg").exists())
            # Segunda pasada: ya esta en cache, no descarga.
            again = images.ensure_set_icons(self.conn, "test")
            self.assertEqual(again, 0)
        finally:
            images._download_bytes = original
            icon = config.icon_cache_dir() / "fin.svg"
            if icon.exists():
                icon.unlink()

    def test_la_ui_tiene_el_boton(self):
        from tests.helpers import ROOT

        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="images-download-all"', html)
        self.assertIn('id="images-cache-summary"', html)
        self.assertIn("/api/images/download-all", js)
        self.assertIn("function pollImagesDownload", js)


if __name__ == "__main__":
    unittest.main()
