# SPDX-License-Identifier: MIT
"""Pruebas finales: textos, iconos de set, recorte de artes y open source."""

from __future__ import annotations

import unittest
from pathlib import Path

from tests.helpers import ROOT, DbTestCase

from app import config
from app.server import Api

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
CSS = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")


class TestSetIcon(DbTestCase):
    def test_sirve_svg_cacheado(self):
        config.ensure_dirs()
        path = config.icon_cache_dir() / "fin.svg"
        path.write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg"></svg>')
        self.conn.execute(
            "INSERT INTO sets(code, name, icon_svg_uri) VALUES('fin', 'Final Fantasy', ?)",
            ("https://example.invalid/fin.svg",),
        )
        api = Api(
            db_path=Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]),
            settings={"allow_image_download": False, "scryfall_user_agent": "test"},
        )
        status, payload, headers = api.handle("GET", "/api/seticon/fin", {}, {})
        self.assertEqual(status, 200)
        self.assertIn(b"<svg", payload)
        self.assertEqual(headers["Content-Type"], "image/svg+xml")
        self.assertIn("max-age=2592000", headers["Cache-Control"])

    def test_set_sin_icono_404(self):
        api = Api(
            db_path=Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]),
            settings={"allow_image_download": False, "scryfall_user_agent": "test"},
        )
        status, payload, _ = api.handle("GET", "/api/seticon/nope", {}, {})
        self.assertEqual(status, 404)
        self.assertIn("error", payload)


class TestTextosFinales(unittest.TestCase):
    def test_cabecera_pie_y_compartir(self):
        self.assertIn("<title>Materia Vault</title>", HTML)
        self.assertIn("Magic: The Gathering · Final Fantasy", HTML)
        self.assertIn("Código abierto bajo licencia", HTML)
        self.assertIn('href="/api/license"', HTML)
        self.assertIn('<option value="collection">Colección</option>', HTML)
        self.assertIn("Exporta la colección o llévatela a otro equipo", HTML)
        self.assertIn("Compara un CSV con la colección sin modificar nada", HTML)
        self.assertIn("Ficha HTML autocontenida, lista para abrir o enviar", HTML)
        self.assertNotIn("Mi colección Magic", HTML)
        self.assertNotIn("Comparte tu colección", HTML)
        self.assertNotIn("tu colección", JS)
        self.assertNotIn("tus artes", JS)


class TestTarjetaFinal(unittest.TestCase):
    def test_numero_con_almohadilla_e_icono(self):
        self.assertIn("#${esc(formatCollectorNumber(item.collector_number))}", JS)
        self.assertIn("function setBadge", JS)
        self.assertIn("/api/seticon/", JS)
        self.assertIn("set-icon", CSS)
        # Sin backdrop-filter: el desenfoque en vivo disparaba la CPU. Se
        # comprueba que NO vuelve a colarse en la tarjeta ni en la barra fija.
        self.assertNotIn("backdrop-filter", CSS)
        self.assertIn("box-shadow: 0 0 16px rgba(124, 92, 255, .45)", CSS)
        self.assertIn("body.cols-4 .mcard-compact", CSS)
        # A 3+ columnas las acciones pasan al detalle (no se quedan en la tarjeta).
        self.assertIn("body.cols-6 .card-actions", CSS)
        self.assertIn("body.cols-6 .mcard-compact .compact-bottom { display: none; }", CSS)
        self.assertIn("title=\"Retirar de la colección\"", JS)
        self.assertIn("aria-label=\"Descartar\"", JS)

    def test_artes_usan_la_misma_imagen_en_tarjeta_y_detalle(self):
        # Miniatura y detalle tiran de la MISMA imagen (el art_crop sin firma de
        # la variante normal) y las dos se pintan en vertical.
        self.assertIn("image_crop_bottom", JS)
        self.assertIn("art-crop-bottom", JS)
        self.assertIn(".art-modal-img.art-crop-bottom", CSS)
        self.assertIn("aspect-ratio: 488 / 680", CSS)
        self.assertIn("object-fit: cover", CSS)
        artcards_src = (ROOT / "app" / "artcards.py").read_text(encoding="utf-8")
        self.assertNotIn('if size == "large" and row["image_art"]', artcards_src)


class TestOpenSource(unittest.TestCase):
    def test_ficheros_y_licencia(self):
        for name in ("LICENSE", "CONTRIBUTING.md", "CODE_OF_CONDUCT.md", "ATTRIBUTION.md"):
            self.assertTrue((ROOT / name).exists(), name)
        license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("MIT License", license_text)
        self.assertIn("2026 Materia Vault contributors", license_text)
        self.assertTrue((ROOT / "app" / "server.py").read_text(encoding="utf-8").startswith(
            "# SPDX-License-Identifier: MIT"
        ))
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for section in ("## Capturas", "## Qué hace", "## Arranque rápido",
                        "## Documentación", "## Licencia"):
            self.assertIn(section, readme)
        for doc in ("docs/manual.md", "docs/api.md", "docs/architecture.md", "docs/build.md",
                    "CHANGELOG.md"):
            self.assertTrue((ROOT / doc).exists(), doc)
        self.assertIn("fan content no oficial", readme.lower())

    def test_gitignore(self):
        text = (ROOT / ".gitignore").read_text(encoding="utf-8")
        for item in ("data/", "runtime/", "dist/", "tmp/", "config/settings.json",
                     "*.db", "*.log", ".pytest_cache", ".ruff_cache", "*.csv"):
            self.assertIn(item, text)


if __name__ == "__main__":
    unittest.main()
