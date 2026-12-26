# SPDX-License-Identifier: MIT
"""Pruebas estaticas de coherencia de la barra unificada (filtros + opciones).

Todas las pestanas con filtros comparten el mismo patron:

    [Filtros ▾ (contador)] [chips activos]      [contador de cartas] [Opciones ▾ / acciones]

* Los filtros son un menu `.menu` que arranca CERRADO (escritorio y movil).
* "Opciones ▾" es el mismo componente `.menu` reutilizable.
"""

from __future__ import annotations

import re
import unittest

from tests.helpers import ROOT

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
CSS = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")

#: Pestanas con barra unificada y sus ids de filtros.
TABS = {
    "coleccion": {
        "toggle": "collection-filter-toggle",
        "chips": "collection-filter-chips",
        "count": "collection-filter-count",
        "panel": "collection-filters-panel",
        "form": "collection-filters",
        "tab_count": "collection-count",
    },
    "faltantes": {
        "toggle": "missing-filter-toggle",
        "chips": "missing-filter-chips",
        "count": "missing-filter-count",
        "panel": "missing-filters-panel",
        "form": "missing-filters",
        "tab_count": "missing-count",
    },
    "ignoradas": {
        "toggle": "ignored-filter-toggle",
        "chips": "ignored-filter-chips",
        "count": "ignored-filter-count",
        "panel": "ignored-filters-panel",
        "form": "ignored-filters",
        "tab_count": "ignored-count",
    },
    "listas": {
        "toggle": "list-filter-toggle",
        "chips": "list-filter-chips",
        "count": "list-filter-count",
        "panel": "list-filters-panel",
        "form": "list-filters",
        "tab_count": "list-count",
    },
}


def section(tab: str) -> str:
    start = HTML.index(f'<section id="tab-{tab}"')
    end = HTML.index("</section>", start)
    return HTML[start:end]


def menu_block(kind: str, name: str) -> str:
    """Bloque HTML del menu `data-menu="<kind>-<name>"` (boton + panel)."""
    marker = f'data-menu="{kind}-{name}"'
    start = HTML.index(marker)
    # el panel termina en el cierre del .menu; se acota por el siguiente menu o seccion
    tail = HTML[start:]
    end = tail.find("</section>")
    return tail[:end if end > 0 else len(tail)]


class TestPatronComun(unittest.TestCase):
    def test_cuatro_pestanas_con_barra_unificada(self):
        self.assertEqual(len(TABS), 4)
        self.assertNotIn('data-tab="artcards"', HTML)
        for tab in TABS:
            self.assertIn(f'data-tab-bar="{tab}"', HTML, tab)
            block = section(tab)
            self.assertIn("tab-bar-left", block, tab)
            self.assertIn("tab-bar-right", block, tab)
            self.assertIn("menu", block, tab)

    def test_cada_pestana_tiene_filtros_chips_contador_y_panel(self):
        for tab, ids in TABS.items():
            block = section(tab)
            self.assertIn(f'id="{ids["toggle"]}"', block, tab)
            self.assertIn(f'id="{ids["chips"]}"', block, tab)
            self.assertIn(f'id="{ids["count"]}"', block, tab)
            self.assertIn(f'id="{ids["panel"]}"', block, tab)
            self.assertIn(f'id="{ids["form"]}"', block, tab)
            self.assertIn(f'id="{ids["tab_count"]}"', block, tab)
            # El boton de filtros es un boton de menu con contador.
            self.assertIn(f'data-filter-toggle="{tab}"', block, tab)
            self.assertIn("filter-count", block, tab)

    def test_filtros_arrancan_cerrados(self):
        for tab, ids in TABS.items():
            block = section(tab)
            # El boton declara aria-expanded="false" y el panel nace oculto.
            self.assertIn('aria-expanded="false"', block, tab)
            self.assertRegex(
                block,
                rf'id="{re.escape(ids["panel"])}"[^>]*\bhidden\b',
                f"el panel de filtros de {tab} debe arrancar con hidden",
            )
        # Nunca se abre solo en escritorio (ya no hay matchMedia para decidirlo).
        self.assertNotIn('matchMedia("(max-width: 760px)")', JS)
        self.assertIn("setFilterPanelOpen(tab, false)", JS)
        # No se guarda el estado abierto/cerrado en localStorage.
        storage_keys = set(re.findall(r'localStorage\.(?:getItem|setItem)\(([^,)]+)', JS))
        self.assertTrue(storage_keys)
        for key in storage_keys:
            self.assertNotIn("open", key.lower(), f"no guardar estado abierto: {key}")
            self.assertNotIn("menu", key.lower(), f"no guardar estado de menus: {key}")

    def test_filtros_no_vuelven_a_la_vieja_clase(self):
        self.assertNotIn('class="filter-panel', HTML)
        self.assertNotIn(".filter-panel", CSS)
        self.assertNotIn("filter-bar", HTML)

    def test_contador_y_chips_siempre_presentes(self):
        self.assertIn("filter-chips", CSS)
        self.assertIn("filter-chip", CSS)
        self.assertIn("filter-count", CSS)
        self.assertIn('data-filter-clear="coleccion"', HTML)
        self.assertIn('data-filter-clear="faltantes"', HTML)
        self.assertIn('data-filter-clear="ignoradas"', HTML)
        self.assertIn('data-filter-clear="listas"', HTML)
        # Artes ya no es pestana: es una categoria dentro de Coleccion / Faltantes.
        self.assertNotIn('data-filter-clear="artes"', HTML)
        self.assertNotIn('data-tab="artcards"', HTML)
        self.assertNotIn('id="tab-artcards"', HTML)


class TestMenuReutilizable(unittest.TestCase):
    def test_componente_menu_en_css(self):
        for selector in (".menu {", ".menu-btn", ".menu-caret", ".menu-panel {",
                         ".menu-panel[hidden]", ".options-panel", ".menu-item",
                         ".tab-bar", ".tab-bar-left", ".tab-bar-right"):
            self.assertIn(selector, CSS, selector)

    def test_componente_menu_en_js(self):
        for fn in ("function setMenuOpen", "function closeAllMenus",
                   "function toggleMenu", "function initMenus"):
            self.assertIn(fn, JS, fn)
        self.assertIn('aria-expanded', JS)
        self.assertIn('event.key !== "Escape"', JS)
        self.assertIn('querySelector(".menu.open")', JS)
        self.assertIn('closest(".menu.open")', JS)
        self.assertIn('closest(".menu-panel button, .menu-panel a")', JS)
        # Se inicializa al arrancar.
        self.assertIn("initMenus();", JS)

    def test_botones_de_menu_accesibles(self):
        buttons = re.findall(r"<button[^>]*data-menu-btn[^>]*>", HTML, re.S)
        self.assertGreaterEqual(len(buttons), 6)  # 4 filtros + 2 opciones (coleccion, listas)
        ids = set(re.findall(r'id="([^"]+)"', HTML))
        for btn in buttons:
            self.assertIn("aria-expanded=", btn)
            self.assertIn("data-menu-btn", btn)
            controls = re.search(r'aria-controls="([^"]+)"', btn)
            self.assertIsNotNone(controls, btn[:80])
            self.assertIn(controls.group(1), ids, f"aria-controls sin panel: {controls.group(1)}")

    def test_paneles_de_menu_ocultos_por_defecto(self):
        panels = re.findall(r'<div class="menu-panel[^"]*" id="([^"]+)"([^>]*)>', HTML)
        self.assertGreaterEqual(len(panels), 6)
        for panel_id, rest in panels:
            self.assertIn("hidden", rest, f"panel {panel_id} sin hidden inicial")
        # Todos los controles de aria-controls apuntan a un panel existente.
        for target in re.findall(r'aria-controls="([^"]+)"', HTML):
            self.assertIn(f'id="{target}"', HTML)


class TestColeccionOpciones(unittest.TestCase):
    def test_opciones_de_coleccion_agrupa_todo(self):
        block = menu_block("opciones", "coleccion")
        self.assertIn('id="collection-export-format"', block)
        self.assertIn('id="collection-export-link"', block)
        self.assertIn("/api/export/collection.csv", block)
        self.assertIn('id="collection-import-btn"', block)
        self.assertIn('id="collection-reset-btn"', block)
        self.assertIn("btn-danger", block)
        self.assertIn("Resetear colección", block)
        self.assertIn("Exportar colección", block)
        self.assertIn("Importar colección", block)

    def test_selector_de_formato_dentro_de_opciones(self):
        section_html = section("coleccion")
        self.assertLess(
            section_html.index('data-menu="opciones-coleccion"'),
            section_html.index('id="collection-export-format"'),
        )
        self.assertLess(
            section_html.index('id="collection-export-format"'),
            section_html.index('id="collection-export-link"'),
        )

    def test_no_queda_toolbar_suelta_en_coleccion(self):
        section_html = section("coleccion")
        bar_at = section_html.index('<div class="tab-bar"')
        before = section_html[:bar_at]
        after = section_html[bar_at:]
        # Unica toolbar: la de los botones del panel de confirmacion del reset.
        self.assertEqual(before.count('class="toolbar"'), 1)
        self.assertIn('id="collection-reset-panel"', before)
        self.assertEqual(after.count('class="toolbar"'), 0)
        # Exportar/importar/resetear ya no estan sueltos antes de la barra.
        for ident in ("collection-import-btn", "collection-reset-btn", "collection-export-format"):
            self.assertNotIn(ident, before, ident)
        # El panel de confirmacion del reset sigue estando al principio.
        self.assertLess(section_html.index('id="collection-reset-panel"'), bar_at)

    def test_contador_y_opciones_a_la_derecha(self):
        section_html = section("coleccion")
        right = section_html.index("tab-bar-right")
        self.assertLess(section_html.index("tab-bar-left"), right)
        self.assertGreater(section_html.index('id="collection-count"'), right)
        self.assertLess(section_html.index('id="collection-count"'),
                        section_html.index('data-menu="opciones-coleccion"'))


class TestFaltantesEIgnoradas(unittest.TestCase):
    def test_faltantes_barra_compacta(self):
        block = section("faltantes")
        self.assertNotIn('class="toolbar"', block)
        self.assertLess(block.index('data-tab-bar="faltantes"'), block.index('id="missing-list"'))
        right = block.index("tab-bar-right")
        for ident in ('id="missing-count"', 'id="missing-export-format"', 'id="missing-export"'):
            self.assertGreater(block.index(ident), right, ident)
        self.assertIn('id="missing-filter-toggle"', block)
        self.assertIn('id="missing-filter-chips"', block)

    def test_ignoradas_sin_banner_y_con_barra(self):
        block = section("ignoradas")
        self.assertNotIn("banner", block)
        self.assertNotIn('class="toolbar"', block)
        right = block.index("tab-bar-right")
        self.assertGreater(block.index('id="ignored-count"'), right)
        self.assertGreater(block.index("/api/export/ignored.csv"), right)
        self.assertIn('id="ignored-filter-toggle"', block)


class TestListas(unittest.TestCase):
    def test_filtros_de_lista(self):
        block = section("listas")
        form = block[block.index('id="list-filters"'):]
        for name in ('name="q"', 'name="set"', 'name="rarity"', 'name="finish"',
                     'name="language"', 'name="color"', 'name="type"'):
            self.assertIn(name, form, name)
        self.assertIn('id="list-filter-toggle"', block)
        self.assertIn('id="list-filter-chips"', block)
        self.assertIn('id="list-filter-count"', block)

    def test_opciones_de_lista(self):
        block = menu_block("opciones", "listas")
        self.assertIn('id="list-export"', block)
        self.assertIn('id="list-import-detail-btn"', block)
        self.assertIn('id="list-delete"', block)
        self.assertIn("Exportar lista", block)
        self.assertIn("Importar en esta lista", block)
        self.assertIn("Borrar lista", block)

    def test_cabecera_de_listas_sin_duplicados(self):
        block = section("listas")
        self.assertEqual(block.count('id="list-import-btn"'), 1)
        self.assertEqual(block.count('id="list-import-detail-btn"'), 1)
        self.assertEqual(block.count('id="list-export"'), 1)
        self.assertEqual(block.count('id="list-delete"'), 1)
        self.assertIn('id="new-list-btn"', block)
        self.assertIn('id="lists-list"', block)
        # La cabecera de listas (list-bar) se mantiene antes de la barra de filtros.
        self.assertLess(block.index('class="list-bar"'), block.index('data-tab-bar="listas"'))

    def test_filtros_de_lista_en_js(self):
        self.assertIn("function renderListItems", JS)
        self.assertIn("function matchesListFilters", JS)
        self.assertIn("function matchesColor", JS)
        self.assertIn("renderListItems()", JS)
        self.assertIn("listas: { form: \"list-filters\"", JS)
        self.assertIn("state.listItems", JS)
        # El nombre real de la lista se guarda (no se saca del titulo con el contador).
        self.assertIn("state.selectedListName", JS)
        self.assertIn("JSON.parse(raw", JS)

    def test_importar_en_esta_lista_usa_el_nombre_real(self):
        self.assertIn("const name = state.selectedListName || document.getElementById(\"list-title\").textContent;", JS)


class TestArtesCategoria(unittest.TestCase):
    """Artes ya no es pestana: es una categoria de Coleccion y Faltantes."""

    def test_categoria_en_coleccion_y_faltantes(self):
        forms = {"coleccion": "collection-filters", "faltantes": "missing-filters"}
        for tab, form_id in forms.items():
            block = section(tab)
            form = block[block.index(f'id="{form_id}"'):]
            self.assertIn('name="kind"', form, tab)
            for value in ('', 'card', 'token', 'emblem', 'art', 'art_gold'):
                self.assertIn(f'value="{value}"', form, tab)
            for label in ("Todo", "Solo cartas", "Solo tokens",
                          "Solo emblemas", "Artes", "Artes doradas"):
                self.assertIn(label, form, tab)

    def test_pestana_artes_eliminada(self):
        self.assertNotIn('data-tab="artcards"', HTML)
        self.assertNotIn('id="tab-artcards"', HTML)
        self.assertNotIn("artcards-filter-toggle", HTML)
        self.assertNotIn("artcards-filter-toggle", JS)
        self.assertNotIn("loadArtcards", JS)
        self.assertNotIn("artes:", JS)

    def test_export_import_y_cargar_en_avanzado(self):
        adv = section("avanzado")
        self.assertIn("/api/artcards/export.csv", adv)
        self.assertIn('id="artcards-import-btn"', adv)
        self.assertIn('id="artcard-populate"', adv)
        self.assertIn("Exportar artes (CSV)", adv)
        self.assertIn("Importar artes", adv)
        self.assertIn("Cargar todas", adv)
        self.assertIn("Importar y exportar", adv)

    def test_cargar_todas_tiene_handler(self):
        self.assertIn('document.getElementById("artcard-populate").addEventListener("click"', JS)
        self.assertIn('api("/api/artcards/populate"', JS)

    def test_js_categoria_y_tarjeta_de_arte(self):
        self.assertIn("const ART_KINDS = [\"art\", \"art_gold\"];", JS)
        self.assertIn("function syncKindFields", JS)
        self.assertIn("function artCompactCard", JS)
        self.assertIn("function artVariantPill", JS)
        self.assertIn("data-artcard-toggle", JS)
        self.assertIn("Añadir a colección", JS)
        self.assertIn("Imagen sin firma: arte de la carta original", JS)


class TestResponsiveYLocalStorage(unittest.TestCase):
    def test_barra_envuelve_en_movil(self):
        # En movil la barra es una sola fila: Filtros a la izquierda y
        # contador + Opciones a la derecha; los chips caen debajo si existen.
        self.assertNotIn(".tab-bar-right { flex: 1 1 100%", CSS)
        self.assertIn(".tab-bar {", CSS)
        self.assertIn("justify-content: space-between", CSS)
        self.assertIn(".tab-bar-right {", CSS)
        self.assertIn("margin-left: auto", CSS)
        self.assertIn(".filter-chips { order: 3; flex: 1 1 100%; }", CSS)
        self.assertIn(".filter-chips:empty { display: none; }", CSS)
        self.assertIn("max-width: calc(100vw - 28px)", CSS)
        self.assertIn("@media (max-width: 760px)", CSS)
        self.assertIn("@media (max-width: 420px)", CSS)

    def test_filtros_se_recuerdan_por_pestana(self):
        self.assertIn('const FILTER_STORAGE = "ffmtg.filters.";', JS)
        self.assertIn("function persistFilters", JS)
        self.assertIn("function restoreFilters", JS)
        for tab in TABS:
            self.assertIn(f"{tab}: {{ form:", JS, tab)
        self.assertNotIn('persistFilters("artes")', JS)

    def test_tablas_de_filtros_incluyen_las_cuatro(self):
        block = JS[JS.index("const FILTER_TABS = {"):JS.index("};", JS.index("const FILTER_TABS = {"))]
        for tab in TABS:
            self.assertIn(f"{tab}:", block)


class TestRegresionesVisuales(unittest.TestCase):
    """Regresiones de la tarjeta compacta y de los filtros."""

    def test_icono_de_set_no_hereda_el_tamano_de_la_tarjeta(self):
        # El bug: `.mcard img` (0,1,1) ganaba a `.set-icon` (0,1,0) y el icono
        # se renderizaba a 100% de ancho (rectangulo blanco gigante).
        self.assertNotIn(".mcard img", CSS)
        self.assertIn(".mcard .card-thumb", CSS)
        self.assertIn(".set-icon", CSS)

    def test_filtros_con_inicio_descriptivo(self):
        self.assertIn('<option value="">Todo</option>', HTML)
        self.assertIn('<option value="">Orden</option>', HTML)
        self.assertNotIn("Cartas y tokens", HTML)

    def test_tipos_de_carta_solo_los_presentes(self):
        # No ofrecer tipos que no existen en el catalogo (Planeswalker, Battle).
        self.assertIn("_present_types", (ROOT / "app" / "collection.py").read_text(encoding="utf-8"))
        self.assertIn("owned_languages", (ROOT / "app" / "collection.py").read_text(encoding="utf-8"))

    def test_columnas_de_1_a_6(self):
        self.assertIn('<option value="1">1</option>', HTML)
        for n in range(1, 7):
            self.assertIn(f"cols-{n}", CSS)
        self.assertIn("body.cols-1 .card-grid", CSS)

    def test_densidad_por_columnas(self):
        # A mas columnas, menos datos en la tarjeta.
        self.assertIn("body.cols-3 .mcard-compact .compact-price", CSS)
        self.assertIn("body.cols-4 .mcard-compact .compact-delta", CSS)
        self.assertIn("body.cols-6 .mcard-compact .compact-bottom { display: none; }", CSS)
        self.assertIn("body.cols-3 .card-actions", CSS)

    def test_precio_y_revalorizacion_en_el_detalle(self):
        self.assertIn("modal-price-line", JS)
        self.assertIn("modal-price-line", CSS)
        self.assertIn("price_eur", (ROOT / "app" / "groups.py").read_text(encoding="utf-8"))
        self.assertIn("delta_pct", (ROOT / "app" / "groups.py").read_text(encoding="utf-8"))

    def test_columnas_solo_en_movil_y_tablet(self):
        # En escritorio manda la rejilla automatica: el selector se oculta y el
        # valor guardado no se aplica.
        self.assertIn(".grid-cols-field { display: none; }", CSS)
        self.assertIn("@media (min-width: 1025px)", CSS)
        self.assertIn("GRID_COLS_MQ", JS)
        self.assertIn("GRID_COLS_MQ.matches", JS)
        self.assertIn('class="field grid-cols-field"', HTML)

    def test_modal_movil_con_dvh_y_safe_area(self):
        self.assertIn("100dvh", CSS)
        self.assertIn("env(safe-area-inset-top)", CSS)
        self.assertIn("position: fixed", CSS)

    def test_pestanas_en_desplegable_en_movil_y_tablet(self):
        self.assertIn('id="tabs-picker-btn"', HTML)
        self.assertIn('id="tabs-picker-panel"', HTML)
        self.assertEqual(HTML.count('data-label='), 8)
        self.assertIn('data-label="Descartadas"', HTML)
        self.assertIn(".tabs-picker { display: none; }", CSS)
        self.assertIn("@media (max-width: 1024px)", CSS)
        self.assertIn(".tabs > .tab,", CSS)
        self.assertIn("tabs-picker-label", JS)
        self.assertIn("tabs-picker", JS)

    def test_tarjeta_no_desborda_en_dos_columnas(self):
        # El precio no se encoge nunca y la fila no envuelve: antes se salia.
        self.assertIn("flex-wrap: nowrap;", CSS)
        self.assertIn("flex: 0 0 auto;\n}", CSS.replace("\r\n", "\n"))
        self.assertIn("text-overflow: ellipsis", CSS)
        # La pildora dorada ya no se recorta.
        self.assertNotIn(".compact-bottom { min-width: 0; overflow: hidden; }", CSS)
        self.assertNotIn(".finish-pills { flex-wrap: nowrap; overflow: hidden; }", CSS)

    def test_todas_las_tarjetas_miden_lo_mismo(self):
        # La fila de revalorizacion se pinta siempre (vacia si no hay dato) para
        # que la rejilla no quede a saltos.
        self.assertIn('class="compact-delta empty"', JS)
        self.assertIn(".mcard-compact .compact-delta.empty { min-height: 1.45em; }", CSS)
        # Y todas las pestanas muestran la misma informacion (sin nombre/rareza).
        self.assertNotIn("compact-title", JS)
        self.assertNotIn("compact-meta", JS)
        self.assertNotIn("compact-title", CSS)
        self.assertNotIn("compact-meta", CSS)

    def test_service_worker_network_first_en_estaticos(self):
        sw = (ROOT / "web" / "sw.js").read_text(encoding="utf-8")
        self.assertNotIn("cache-first", sw)
        self.assertIn("network-first", sw)
        self.assertIn("ffmtg-shell-v3", sw)


if __name__ == "__main__":
    unittest.main()
