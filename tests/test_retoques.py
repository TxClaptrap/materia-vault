# SPDX-License-Identifier: MIT
"""Retoques de coherencia: resumen, idiomas, banners, menu Mas y deshacer."""

from __future__ import annotations

import re
import unittest
from collections import Counter
from pathlib import Path

from tests.helpers import ROOT, DbTestCase

from app import activity, alerts, collection, config, groups
from app.server import Api

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
CSS = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")


def _section(tab: str) -> str:
    start = HTML.index(f'<section id="tab-{tab}"')
    end = HTML.index("</section>", start)
    return HTML[start:end]


class TestResumenTarjetasYFaltantes(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()

    def test_summary_cards_y_by_set(self):
        s = collection.summary(self.conn)
        col = s["collection"]
        expected_cards = self.conn.execute(
            """SELECT COUNT(DISTINCT p.set_code || '|' || p.collector_number || '|' ||
                              COALESCE(p.oracle_id, '')) AS n
               FROM collection_items ci
               JOIN variants v ON v.id = ci.variant_id
               JOIN printings p ON p.scryfall_id = v.scryfall_id
               WHERE ci.counts_as_owned = 1"""
        ).fetchone()["n"]
        self.assertEqual(col["cards"], expected_cards)
        self.assertEqual(col["cards"], col["printings"])
        self.assertIn("variants", col)  # compatibilidad

        self.assertTrue(s["by_set"])
        for row in s["by_set"]:
            self.assertIn("cards", row)
            self.assertIn("value", row)
            self.assertIsInstance(row["value"], (int, float))
        first = s["by_set"][0]
        db_val = self.conn.execute(
            """SELECT ROUND(COALESCE(SUM(COALESCE(v.price_eur, 0) * ci.quantity), 0), 2) AS value,
                      COUNT(DISTINCT p.set_code || '|' || p.collector_number || '|' ||
                                     COALESCE(p.oracle_id, '')) AS cards
               FROM collection_items ci
               JOIN variants v ON v.id = ci.variant_id
               JOIN printings p ON p.scryfall_id = v.scryfall_id
               WHERE ci.counts_as_owned = 1 AND p.set_code = ?""",
            (first["set_code"],),
        ).fetchone()
        self.assertEqual(first["cards"], db_val["cards"])
        self.assertAlmostEqual(first["value"], db_val["value"], places=2)

    def test_missing_by_finish_coherente(self):
        s = collection.summary(self.conn)
        missing = s["missing"]
        bf = missing["by_finish"]
        self.assertEqual(set(bf), {"nonfoil", "foil"})

        counts = Counter()
        both = 0
        page = 1
        total = 0
        while True:
            data = groups.missing_groups(self.conn, page=page, per_page=200)
            total = data["total"]
            for item in data["items"]:
                mf = item.get("missing_finishes") or []
                for f in mf:
                    counts[f] += 1
                if len(mf) > 1:
                    both += 1
            if page * data["per_page"] >= total or not data["items"]:
                break
            page += 1
        self.assertEqual(missing["total"], total)
        self.assertEqual(bf["nonfoil"], counts["nonfoil"])
        self.assertEqual(bf["foil"], counts["foil"])
        # Coherencia: cada grupo con ese acabado pendiente; los que tienen los dos
        # pendientes se cuentan en ambos, por eso se descuentan una vez.
        self.assertEqual(bf["nonfoil"] + bf["foil"] - both, total)
        self.assertEqual(missing["english"], groups.count_missing_groups(self.conn, 1, "en"))


class TestBorrarAlertaDeshacer(DbTestCase):
    def setUp(self):
        super().setUp()
        self.prepare()
        item = groups.missing_groups(self.conn, per_page=1)["items"][0]
        self.gk = item["group_key"]
        self.finish = item["missing_finishes"][0] if item.get("missing_finishes") else "nonfoil"

    def test_delete_alert_registra_historial_y_se_puede_deshacer(self):
        created = alerts.create_alert(self.conn, self.gk, self.finish, 1.0)
        self.assertTrue(alerts.delete_alert(self.conn, created["id"]))
        self.assertIsNone(alerts.get_alert(self.conn, created["id"]))
        log = activity.list_activity(self.conn, 5)["items"]
        self.assertEqual(log[0]["kind"], "alert_delete")
        self.assertTrue(log[0]["undoable"])
        activity.undo(self.conn, log[0]["id"])
        restored = alerts.get_alert(self.conn, created["id"])
        self.assertIsNotNone(restored)
        self.assertEqual(restored["finish"], self.finish)
        activity.redo(self.conn, log[0]["id"])
        self.assertIsNone(alerts.get_alert(self.conn, created["id"]))

    def test_api_delete_alert_devuelve_activity_id(self):
        created = alerts.create_alert(self.conn, self.gk, self.finish, 2.0)
        api = Api(
            db_path=Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]),
            settings={"allow_image_download": False, "scryfall_user_agent": "test"},
        )
        status, payload, _ = api.handle("DELETE", f"/api/alerts/{created['id']}", {}, {})
        self.assertEqual(status, 200)
        self.assertIn("activity_id", payload)


class TestUiRetoques(unittest.TestCase):
    def test_resumen_hints_y_tabla(self):
        self.assertIn("tarjetas", JS)
        self.assertIn("c.cards ?? c.printings ?? c.variants", JS)
        self.assertIn("function missingFinishHint", JS)
        self.assertIn("nonfoil ·", JS)
        self.assertIn("foil", JS)
        self.assertNotIn("en inglés</div>", JS)
        for col in ("<th>Set</th>", "<th>Nombre</th>", 'class="num">Unidades</th>',
                    'class="num">Tarjetas</th>', 'class="num">Precio</th>'):
            self.assertIn(col, HTML)
        self.assertIn("s.value", JS)
        self.assertIn("colspan=\"5\"", JS)

    def test_filtro_idioma_con_sentido(self):
        col = _section("coleccion")
        self.assertIn('name="language" aria-label="Idioma de la copia"', col)
        self.assertIn("Idioma de la copia", col)
        self.assertIn("Filtra por el idioma de las copias", col)
        falt = _section("faltantes")
        self.assertIn('name="language" aria-label="Idioma de la carta"', falt)
        self.assertIn("Idioma de la carta", falt)
        self.assertIn("Filtra por el idioma en que existe la impresión", falt)
        ign = _section("ignoradas")
        self.assertIn('name="language" aria-label="Idioma de la carta"', ign)
        self.assertIn("Idioma de la carta", ign)

    def test_banners_largos_fuera(self):
        alertas = _section("alertas")
        self.assertNotIn("banner banner-info", alertas)
        self.assertIn("se comprueban al actualizar precios", alertas)
        compartir = _section("compartir")
        self.assertNotIn("banner banner-info", compartir)
        self.assertNotIn("sin JavaScript ni", compartir)
        self.assertNotIn("sin conexión", compartir)
        self.assertIn("Ficha HTML autocontenida", compartir)
        self.assertIn("sin modificar nada", compartir)

    def test_cargar_todas_oculto_sin_candidatas(self):
        self.assertIn("async function loadArtcardCandidates", JS)
        self.assertIn("/api/artcards/candidates", JS)
        self.assertIn('btn.classList.toggle("hidden", n <= 0)', JS)
        self.assertIn("Cargar todas (${num(n)})", JS)
        self.assertIn("loadArtcardCandidates();", JS)
        self.assertIn('id="artcard-populate"', HTML)

    def test_menu_mas_en_movil(self):
        # HTML: Alertas/Compartir de escritorio + menu "Mas" movil.
        self.assertIn('class="tab tab-desktop" data-tab="alertas"', HTML)
        self.assertIn('class="tab tab-desktop" data-tab="compartir"', HTML)
        self.assertIn('class="menu tabs-more" data-menu="tabs-more"', HTML)
        self.assertIn('id="tabs-more-toggle"', HTML)
        self.assertIn('data-menu-btn', HTML)
        self.assertIn('aria-expanded="false"', HTML)
        self.assertIn('aria-controls="tabs-more-panel"', HTML)
        panel = HTML[HTML.index('id="tabs-more-panel"'):]
        panel = panel[:panel.index("</div>")]
        self.assertIn('data-tab="alertas"', panel)
        self.assertIn('data-tab="compartir"', panel)
        self.assertIn('id="alerts-badge-more"', HTML)
        self.assertIn('id="alerts-badge-menu"', HTML)
        self.assertIn("Más <span", HTML)
        # CSS: oculto en escritorio, visible en movil y sin salirse de pantalla.
        self.assertIn(".tabs-more { display: none; }", CSS)
        self.assertIn(".tabs .tab-desktop { display: none; }", CSS)
        self.assertIn(".tabs-more { display: inline-flex; }", CSS)
        self.assertIn("position: fixed", CSS)
        self.assertIn("max-width: calc(100vw - 24px)", CSS)
        # JS: showTab marca Mas, badge en los tres sitios y posicion fija.
        self.assertIn('const moreToggle = document.getElementById("tabs-more-toggle")', JS)
        self.assertIn('moreToggle.classList.toggle("active", inMore)', JS)
        self.assertIn('document.querySelectorAll(".alerts-badge")', JS)
        self.assertIn('menu.classList.contains("tabs-more")', JS)
        self.assertIn("panel.style.top", JS)

    def test_deshacer_en_acciones_principales(self):
        # Renombrar lista y borrar alerta usan toastWithUndo y boton/registro.
        self.assertIn('id="list-rename-btn"', HTML)
        self.assertIn('toastWithUndo("Lista renombrada", updated)', JS)
        self.assertIn('toastWithUndo("Alerta quitada", res)', JS)
        self.assertEqual(JS.count('toastWithUndo("Alerta quitada", res)'), 2)
        self.assertIn("function toastWithUndo", JS)
        self.assertIn("data-undo-activity", JS)
        for texto in ('toastWithUndo("Lista creada", created)',
                      'toastWithUndo("Lista borrada", deleted)',
                      'toastWithUndo("Nota guardada", res)',
                      'toastWithUndo("Movida a otra lista", res)'):
            self.assertIn(texto, JS)


class TestTextosCortosYRejilla(unittest.TestCase):
    def test_helper_plural_y_contadores_cortos(self):
        self.assertIn("function plural(n, singular, pluralForm)", JS)
        self.assertIn('plural(data.total, "carta", "cartas")', JS)
        self.assertIn('plural(data.total, "falta", "faltan")', JS)
        self.assertIn('plural(data.total, "descartada", "descartadas")', JS)
        self.assertIn('plural(data.total, "arte", "artes")', JS)
        self.assertIn("${num(filtered.length)} de ${num(items.length)}", JS)
        self.assertIn('plural(items.length, "carta", "cartas")', JS)
        # Ya no quedan frases largas ni plurales tipo "1 cartas".
        for viejo in ("cartas en tu colección", "cartas que te faltan",
                      "cartas descartadas",
                      "${num((data.lists || {}).items || 0)} cartas apuntadas",
                      "${num(c.cards ?? c.printings ?? c.variants)} tarjetas",
                      "${num(cat.variants)} variantes"):
            self.assertNotIn(viejo, JS, viejo)
        # Resumen y alertas usan el helper.
        self.assertIn('plural(c.cards ?? c.printings ?? c.variants, "tarjeta", "tarjetas")', JS)
        self.assertIn('plural((data.lists || {}).items || 0, "carta apuntada", "cartas apuntadas")', JS)
        self.assertIn('plural(cat.variants, "variante", "variantes")', JS)
        self.assertIn('plural(summary.total, "alerta", "alertas")', JS)
        self.assertIn('plural(summary.triggered, "saltada", "saltadas")', JS)

    def test_control_tarjetas_por_fila_en_los_cuatro_menus(self):
        self.assertEqual(HTML.count('class="grid-cols-select"'), 4)
        for menu in ("opciones-coleccion", "opciones-faltantes",
                     "opciones-ignoradas", "opciones-listas"):
            start = HTML.index(f'data-menu="{menu}"')
            block = HTML[start:HTML.index("</section>", start)]
            self.assertIn('class="grid-cols-select"', block, menu)
            self.assertIn("Tarjetas por fila", block, menu)
            self.assertIn('aria-label="Tarjetas por fila"', block, menu)
            for value, label in (("", "Auto"), ("2", "2"), ("3", "3"),
                                 ("4", "4"), ("5", "5"), ("6", "6")):
                self.assertIn(f'<option value="{value}">{label}</option>', block, menu)

    def test_rejilla_global_persistente_y_css(self):
        self.assertIn('const GRID_COLS_KEY = "ffmtg.gridCols";', JS)
        self.assertIn("function applyGridCols", JS)
        self.assertIn("function syncGridColsSelects", JS)
        self.assertIn("function initGridCols", JS)
        self.assertIn("initGridCols();", JS)
        self.assertIn("localStorage.setItem(GRID_COLS_KEY, value)", JS)
        self.assertIn("localStorage.removeItem(GRID_COLS_KEY)", JS)
        self.assertIn('document.body.classList.add(`cols-${clean}`)', JS)
        self.assertIn('document.querySelectorAll(".grid-cols-select")', JS)
        for n in range(2, 7):
            self.assertIn(f"body.cols-{n} .card-grid {{ grid-template-columns: repeat({n}, minmax(0, 1fr)); }}", CSS)
        # En movil (<=760) el valor por defecto es 2 columnas en todas las rejillas.
        self.assertIn(".card-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }", CSS)
        # El ajuste cols-N manda tambien en movil: sin tope a 3.
        self.assertNotIn("repeat(3, minmax(0, 1fr)); }\n  body.cols-4", CSS)
        self.assertNotIn("body.cols-4 .card-grid,", CSS)
        # Listas usan la rejilla normal; la clase --wide ya no existe.
        self.assertIn('<div id="list-items" class="card-grid"></div>', HTML)
        self.assertNotIn("card-grid--wide", HTML)
        self.assertNotIn("card-grid--wide", CSS)
        # Defensas de 360 px: elipsis en numero y precios/pildoras sin desbordar.
        self.assertIn(".mcard-compact .compact-number {", CSS)
        self.assertIn("text-overflow: ellipsis", CSS)
        self.assertIn("flex: 0 0 auto;", CSS)
        self.assertIn(".mcard-compact .pill-art { flex: 0 0 auto; }", CSS)
        # El precio ya no se encoge (antes se salia de la tarjeta).
        self.assertIn("white-space: nowrap;\n  flex: 0 0 auto;", CSS.replace("\r\n", "\n"))


if __name__ == "__main__":
    unittest.main()
