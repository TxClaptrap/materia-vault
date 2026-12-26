# SPDX-License-Identifier: MIT
"""Pruebas estaticas de la interfaz (navegacion, lenguaje y acciones)."""

from __future__ import annotations

import re
import unittest

from tests.helpers import ROOT

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
CSS = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")


class TestNavegacion(unittest.TestCase):
    def test_pestanas_principales(self):
        for tab in ("resumen", "coleccion", "faltantes", "listas", "avanzado"):
            self.assertIn(f'data-tab="{tab}"', HTML)
        # Artes ya no es pestana: es una categoria de Coleccion y Faltantes.
        self.assertNotIn('data-tab="artcards"', HTML)

    def test_avanzado_es_plegable(self):
        self.assertIn('id="tab-avanzado"', HTML)
        self.assertGreaterEqual(HTML.count("<details"), 4)
        self.assertIn("<summary>", HTML)

    def test_textos_tecnicos_fuera_de_pestanas_normales(self):
        # Los detalles de implementacion no deben ser el texto protagonista.
        for forbidden in (
            "Faltantes calculados contra el catálogo",
            "Inclusión auditable: cada set o carta",
            "Las art cards no cuentan aquí",
        ):
            self.assertNotIn(forbidden, HTML)

    def test_lenguaje_claro_en_botones(self):
        for label in (
            "Añadir a la colección",
            "Retirar de la colección",
            "Descartar",
            "Restaurar en faltantes",
            "Nueva lista",
            "Exportar",
        ):
            self.assertIn(label, HTML + JS)


class TestAcciones(unittest.TestCase):
    def test_acciones_por_variante(self):
        # Rediseno: la tarjeta solo trae Quitar (coleccion) y No me interesa
        # (faltantes); restaurar va por grupo desde la pestana de ignoradas.
        self.assertIn('data-group-action="remove"', JS)
        self.assertIn('data-group-action="ignore"', JS)
        self.assertIn("data-ignored-restore", JS)
        for action in ('"add"', '"remove"', '"ignore"', '"restore"'):
            self.assertIn(f"action === {action}", JS)

    def test_backdrop_no_cierra_con_selects(self):
        # Regresion: el clic en un <select> no debe cerrar el dialogo.
        self.assertIn("if (event.target !== dialog) return;", JS)
        idx = JS.index("event.target !== dialog")
        self.assertLess(idx, JS.index("dialog.close()", idx))

    def test_delegados_ignoran_selects(self):
        self.assertIn('closest("button, a, input, select, textarea")', JS)
        self.assertIn('closest("[data-group-key]")', JS)
        self.assertIn('closest("[data-card-id]")', JS)

    def test_pestana_no_me_interesa(self):
        self.assertIn('data-tab="ignoradas"', HTML)
        self.assertIn('id="tab-ignoradas"', HTML)
        self.assertIn("loadIgnored", JS)
        self.assertIn("/api/missing/ignored", JS)
        self.assertNotIn("missing-show-ignored", HTML)
        self.assertNotIn("missing-show-ignored", JS)

    def test_artes_usan_su_propia_ruta_de_imagen(self):
        self.assertIn("/api/artcards/${a.id}/image", JS)
        self.assertIn("openArtcard", JS)
        self.assertIn("artcard-modal-toggle", JS)
        self.assertIn("data-artcard-id", JS)

    def test_artes_no_ofrecen_acciones_de_coleccion(self):
        # El visor de artes no debe permitir anadir a la coleccion principal.
        start = JS.index("function renderArtcard")
        end = JS.index("async function loadAdvanced", start)
        block = JS[start:end]
        self.assertNotIn("/api/collection/add", block)
        self.assertNotIn("modal-add", block)
        # Artes ya no tiene pestana: viven como categoria en Coleccion/Faltantes.
        self.assertNotIn('id="artcards-missing"', HTML)
        self.assertNotIn('id="artcards-owned"', HTML)
        self.assertNotIn('id="tab-artcards"', HTML)
        self.assertIn("data-artcard-toggle", JS)
        # Ya no hay flujo de revision con estados en la pestana de artes.
        self.assertNotIn("artcard-status", JS)
        self.assertNotIn("Confirmar</button>", JS)

    def test_selector_de_idioma_por_acabado(self):
        self.assertIn('id="group-finish"', JS)
        self.assertIn('id="group-language"', JS)
        self.assertIn("fillLanguages", JS)

    def test_textos_tecnicos_fuera_de_pestanas_normales(self):
        for forbidden in (
            "El usuario indica",
            "PENDIENTE DE CONFIRMACION",
            "gold-stamped; el campo",
        ):
            self.assertNotIn(forbidden, HTML)

    def test_modal_tiene_acciones(self):
        for element in ("modal-add", "modal-remove", "modal-ignore", "modal-restore", "modal-list-add"):
            self.assertIn(f'id="{element}"', JS)

    def test_confirmacion_en_borrados(self):
        # Dialogo propio en vez del confirm() nativo (que muestra el origen).
        self.assertIn("function askConfirm", JS)
        self.assertIn('askConfirm("¿Quitar esta variante de la colección?"', JS)
        self.assertIn('askConfirm("¿Borrar esta lista?', JS)
        self.assertIn('askConfirm("¿Quitar esta carta de la lista?', JS)
        self.assertNotIn("confirm(\"", JS)

    def test_mensajes_de_exito_y_error(self):
        self.assertIn("function toast", JS)
        self.assertIn("toast-ok", CSS)
        self.assertIn("toast-error", CSS)

    def test_import_export_en_avanzado(self):
        # Avanzado solo conserva la copia completa ZIP.
        for endpoint in ("/api/export/zip", "/api/import/zip"):
            self.assertIn(endpoint, HTML + JS)
        # Las exportaciones contextuales viven en cada pestaña.
        self.assertIn("/api/export/collection.csv", HTML)
        self.assertIn("/api/artcards/export.csv", HTML)
        self.assertIn("/api/export/ignored.csv", HTML)
        self.assertNotIn('id="import-target"', HTML)

    def test_selector_de_variante_en_el_visor(self):
        self.assertIn("modal-variant", JS)
        self.assertIn("data-owned", JS)


class TestResponsiveYAccesibilidad(unittest.TestCase):
    def test_media_query_movil(self):
        self.assertIn("@media (max-width: 760px)", CSS)

    def test_tarjetas_accesibles(self):
        self.assertIn('role="button"', JS)
        self.assertIn("tabindex=", JS)
        self.assertIn("aria-label=", JS)

    def test_dialogo_semantico(self):
        self.assertIn('<dialog id="card-modal"', HTML)
        self.assertIn('aria-labelledby="card-modal-title"', HTML)


if __name__ == "__main__":
    unittest.main()
