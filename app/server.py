# SPDX-License-Identifier: MIT
"""Servidor HTTP local (127.0.0.1) con API JSON y ficheros estaticos.

Sin frameworks: http.server de la biblioteca estandar. La logica de la API vive
en `Api.handle`, que se puede probar sin abrir sockets.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
from datetime import timezone
from email.utils import formatdate, parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import (
    __version__,
    activity,
    alerts,
    artcards,
    backup,
    bulk,
    catalog,
    collection,
    collection_ops,
    config,
    coverage,
    curation,
    db,
    demo,
    exports,
    groups,
    history,
    images,
    importer,
    lists,
    newsets,
    prices,
    share,
    transfer,
)
from .scryfall import ScryfallClient

#: Ruta del CSV original de ManaBox (solo lectura). Se puede cambiar con
#: `FFMTG_CSV`; por defecto se busca junto al proyecto, sin rutas personales.
DEFAULT_CSV = Path(
    os.environ.get(
        "FFMTG_CSV",
        str(config.BASE_DIR.parents[1] / "data" / "LocalSend" / "Final Fantasy MTG.csv"),
    )
)


def _int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _truthy(value) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


class Api:
    """Capa de aplicacion: rutas -> (status, payload, headers)."""

    def __init__(self, db_path: str | Path | None = None, settings: dict | None = None):
        self.db_path = Path(db_path) if db_path else config.db_path()
        self.settings = settings or config.load_settings()
        conn = self.conn()
        db.init_db(conn)
        try:
            # Primera foto del historico de valor: si aun no hay ninguna, se
            # guarda la de hoy para que el grafico tenga punto de partida.
            if history.value_history(conn, days=None)["count"] == 0:
                history.snapshot_value(conn)
        except Exception:
            pass
        conn.close()
        self._sync_lock = threading.Lock()
        self.sync_state: dict = {"running": False, "kind": None, "message": "", "progress": 0}

    # -- utilidades --------------------------------------------------------
    def conn(self):
        return db.connect(self.db_path)

    def _json(self, payload, status: int = 200, headers: dict | None = None):
        return status, payload, headers or {}

    def _csv(self, text: str, filename: str, extra_headers: dict | None = None):
        headers = {
            "Content-Type": "text/csv; charset=utf-8",
            "Content-Disposition": f'attachment; filename="{filename}"',
        }
        for key, value in (extra_headers or {}).items():
            if value in (None, ""):
                continue
            safe = str(value).encode("latin-1", "replace").decode("latin-1")
            headers[str(key)] = safe.replace("\r", " ").replace("\n", " ")
        return (200, text.encode("utf-8-sig"), headers)

    @staticmethod
    def _max_activity(conn) -> int:
        row = conn.execute("SELECT COALESCE(MAX(id), 0) AS n FROM activity_log").fetchone()
        return int(row["n"] or 0)

    # -- router ------------------------------------------------------------
    ROUTES = [
        ("GET", r"^/api/health$", "health"),
        ("GET", r"^/api/license$", "license_text"),
        ("GET", r"^/api/summary$", "summary"),
        ("GET", r"^/api/filters$", "filters"),
        ("GET", r"^/api/collection$", "collection_list"),
        ("POST", r"^/api/collection/add$", "collection_add"),
        ("POST", r"^/api/collection/remove$", "collection_remove"),
        ("POST", r"^/api/collection/reset$", "collection_reset"),
        ("POST", r"^/api/collection/item/(?P<id>\d+)$", "collection_item_update"),
        ("DELETE", r"^/api/collection/item/(?P<id>\d+)$", "collection_item_delete"),
        ("GET", r"^/api/variant/(?P<vid>\d+)$", "variant_state"),
        ("GET", r"^/api/group/(?P<gk>[^/]+)$", "group_detail"),
        ("POST", r"^/api/missing/ignore$", "missing_ignore"),
        ("POST", r"^/api/missing/restore$", "missing_restore"),
        ("POST", r"^/api/missing/restore-group$", "missing_restore_group"),
        ("GET", r"^/api/missing/ignored$", "missing_ignored"),
        ("GET", r"^/api/lists$", "lists_all"),
        ("POST", r"^/api/lists$", "lists_create"),
        ("POST", r"^/api/lists/(?P<id>\d+)$", "lists_update"),
        ("DELETE", r"^/api/lists/(?P<id>\d+)$", "lists_delete"),
        ("GET", r"^/api/lists/(?P<id>\d+)/items$", "lists_items"),
        ("POST", r"^/api/lists/(?P<id>\d+)/items$", "lists_add_item"),
        ("POST", r"^/api/lists/items/(?P<id>\d+)$", "lists_update_item"),
        ("DELETE", r"^/api/lists/items/(?P<id>\d+)$", "lists_delete_item"),
        ("POST", r"^/api/lists/items/(?P<id>\d+)/move$", "lists_move_item"),
        ("POST", r"^/api/lists/items/(?P<id>\d+)/move-to-collection$", "lists_move_to_collection"),
        ("GET", r"^/api/lists/(?P<id>\d+)/export\.csv$", "lists_export"),
        ("GET", r"^/api/export/collection\.csv$", "export_collection"),
        ("GET", r"^/api/export/lists\.csv$", "export_lists"),
        ("GET", r"^/api/export/ignored\.csv$", "export_ignored"),
        ("GET", r"^/api/export/zip$", "export_zip"),
        ("POST", r"^/api/import/collection$", "import_collection"),
        ("POST", r"^/api/import/list$", "import_list"),
        ("POST", r"^/api/import/artcards$", "import_artcards"),
        ("POST", r"^/api/import/zip$", "import_zip"),
        ("GET", r"^/api/card/(?P<sid>[0-9a-fA-F-]+)$", "card_detail"),
        ("GET", r"^/api/missing$", "missing_list"),
        ("GET", r"^/api/missing/export\.csv$", "missing_export"),
        ("GET", r"^/api/price-compare$", "price_compare"),
        ("GET", r"^/api/artcards$", "artcards_list"),
        ("POST", r"^/api/artcards$", "artcards_create"),
        ("GET", r"^/api/artcards/export\.csv$", "artcards_export"),
        ("GET", r"^/api/artcards/candidates$", "artcards_candidates"),
        ("POST", r"^/api/artcards/populate$", "artcards_populate"),
        ("GET", r"^/api/artcards/(?P<id>\d+)$", "artcards_detail"),
        ("GET", r"^/api/artcards/(?P<id>\d+)/image$", "artcards_image"),
        ("GET", r"^/api/seticon/(?P<code>[a-zA-Z0-9]+)$", "seticon"),
        ("POST", r"^/api/artcards/from-catalog/(?P<id>\d+)$", "artcards_from_catalog"),
        ("POST", r"^/api/artcards/(?P<id>\d+)$", "artcards_update"),
        ("POST", r"^/api/artcards/(?P<id>\d+)/owned$", "artcards_owned"),
        ("GET", r"^/api/inclusion$", "inclusion_list"),
        ("POST", r"^/api/inclusion$", "inclusion_set"),
        ("GET", r"^/api/coverage$", "coverage_get"),
        ("GET", r"^/api/coverage\.md$", "coverage_markdown"),
        ("POST", r"^/api/coverage/report$", "coverage_report"),
        ("GET", r"^/api/candidates$", "candidates_list"),
        ("POST", r"^/api/candidates/(?P<id>\d+)/promote$", "candidates_promote"),
        ("POST", r"^/api/candidates/(?P<id>\d+)/dismiss$", "candidates_dismiss"),
        ("GET", r"^/api/curation$", "curation_get"),
        ("GET", r"^/api/curation\.csv$", "curation_csv"),
        ("POST", r"^/api/curate$", "curation_run"),
        ("GET", r"^/api/bulk$", "bulk_status"),
        ("GET", r"^/api/backups$", "backups_list"),
        ("GET", r"^/api/sync/status$", "sync_status"),
        ("GET", r"^/api/sync/log$", "sync_log"),
        ("POST", r"^/api/sync/catalog$", "sync_catalog"),
        ("POST", r"^/api/sync/prices$", "sync_prices"),
        ("POST", r"^/api/import$", "import_csv"),
        ("GET", r"^/api/value-history$", "value_history"),
        ("GET", r"^/api/alerts$", "alerts_list"),
        ("POST", r"^/api/alerts$", "alerts_create"),
        ("DELETE", r"^/api/alerts/(?P<id>\d+)$", "alerts_delete"),
        ("POST", r"^/api/alerts/(?P<id>\d+)/ack$", "alerts_ack"),
        ("POST", r"^/api/images/prefetch$", "images_prefetch"),
        ("POST", r"^/api/images/download-all$", "images_download_all"),
        ("GET", r"^/api/images/download-all$", "images_download_status"),
        ("POST", r"^/api/demo-data$", "demo_data"),
        ("GET", r"^/api/activity$", "activity_list"),
        ("POST", r"^/api/activity/(?P<id>\d+)/undo$", "activity_undo"),
        ("POST", r"^/api/activity/(?P<id>\d+)/redo$", "activity_redo"),
        ("GET", r"^/api/share/collection\.html$", "share_html"),
        ("POST", r"^/api/compare$", "compare"),
        ("GET", r"^/api/settings$", "settings_get"),
        ("POST", r"^/api/settings$", "settings_patch"),
        ("POST", r"^/api/backups/extra/test$", "backup_extra_test"),
        ("POST", r"^/api/server/restart$", "server_restart"),
        ("POST", r"^/api/sets/check$", "sets_check"),
        ("GET", r"^/api/image/(?P<sid>[0-9a-fA-F-]+)$", "image"),
    ]

    def handle(self, method: str, path: str, query: dict | None = None, body: dict | None = None):
        query = query or {}
        body = body or {}
        for route_method, pattern, name in self.ROUTES:
            if route_method != method:
                continue
            match = re.match(pattern, path)
            if not match:
                continue
            handler = getattr(self, name)
            try:
                return handler(query=query, body=body, **match.groupdict())
            except ValueError as exc:
                return self._json({"error": str(exc)}, 400)
            except Exception as exc:  # no romper el servidor por una ruta
                traceback.print_exc()
                return self._json({"error": f"Error interno: {exc}"}, 500)
        return self._json({"error": "Ruta no encontrada"}, 404)

    # -- endpoints ---------------------------------------------------------
    def health(self, **_):
        # `instance` identifica ESTA instalacion: el lanzador lo usa para no
        # engancharse al servidor de otra copia (o de otro programa) que ya
        # este escuchando en el mismo puerto.
        return self._json({
            "ok": True,
            "version": __version__,
            "instance": config.instance_id(),
        })

    def license_text(self, **_):
        """Licencia del proyecto (MIT), para el enlace del pie."""
        path = config.BASE_DIR / "LICENSE"
        if not path.exists():
            raise ValueError("No se encontro el fichero de licencia")
        return 200, path.read_text(encoding="utf-8").encode("utf-8"), {
            "Content-Type": "text/plain; charset=utf-8",
        }

    def summary(self, **_):
        conn = self.conn()
        try:
            data = collection.summary(
                conn, target_quantity=_int(self.settings.get("missing_target_quantity"), 1)
            )
            data["images_cache"] = images.cache_stats()
            data["sync"] = self.sync_state
            data["new_sets"] = newsets.stored_result(conn)
            return self._json(data)
        finally:
            conn.close()

    def filters(self, **_):
        conn = self.conn()
        try:
            return self._json(collection.filter_options(conn))
        finally:
            conn.close()

    def _variant_from_body(self, conn, body: dict) -> int:
        """Acepta variant_id o (scryfall_id + finish + language)."""
        if body.get("variant_id"):
            return int(body["variant_id"])
        sid = (body.get("scryfall_id") or "").strip()
        if not sid:
            raise ValueError("Falta variant_id o scryfall_id")
        return collection_ops.resolve_variant(
            conn,
            sid,
            body.get("finish") or "nonfoil",
            body.get("language") or "en",
            strict=True,
        )

    def _binary(self, data: bytes, content_type: str, filename: str):
        return (
            200,
            data,
            {
                "Content-Type": content_type,
                "Content-Disposition": f'attachment; filename="{filename}"',
            },
        )

    # -- coleccion ---------------------------------------------------------
    def collection_add(self, body, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                variant_id = self._variant_from_body(conn, body)
                result = collection_ops.add_to_collection(
                    conn,
                    variant_id,
                    quantity=int(body.get("quantity") or 1),
                    condition=body.get("condition") or "near_mint",
                    purchase_price=body.get("purchase_price"),
                    currency=body.get("currency") or "EUR",
                    notes=body.get("notes"),
                )
            return self._json(result, 201)
        finally:
            conn.close()

    def collection_remove(self, body, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                variant_id = self._variant_from_body(conn, body)
                quantity = body.get("quantity")
                result = collection_ops.remove_variant(
                    conn, variant_id, None if quantity in (None, "") else int(quantity)
                )
            return self._json(result)
        finally:
            conn.close()

    def collection_reset(self, body, **_):
        """Vacía SOLO la colección principal. Exige la frase exacta RESET."""
        if str(body.get("confirm") or "").strip() != "RESET":
            raise ValueError('Escribe RESET para confirmar el vaciado de la colección')
        conn = self.conn()
        try:
            backup_path = backup.backup_before_write("reset-collection", conn=conn)
            with db.transaction(conn):
                result = collection_ops.reset_collection(conn)
            result["backup"] = str(backup_path) if backup_path else None
            return self._json(result)
        finally:
            conn.close()

    def collection_item_update(self, id, body, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                result = collection_ops.update_item(
                    conn,
                    int(id),
                    quantity=body.get("quantity"),
                    condition=body.get("condition"),
                    notes=body.get("notes"),
                    purchase_price=body.get("purchase_price"),
                )
            if not result:
                return self._json({"error": "Ejemplar no encontrado"}, 404)
            return self._json(result)
        finally:
            conn.close()

    def collection_item_delete(self, id, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                result = collection_ops.delete_item(conn, int(id))
            if not result:
                return self._json({"error": "Ejemplar no encontrado"}, 404)
            return self._json(result)
        finally:
            conn.close()

    def variant_state(self, vid, **_):
        conn = self.conn()
        try:
            state = collection_ops.variant_state(conn, int(vid))
            state["items"] = collection_ops.collection_items_for_variant(conn, int(vid))
            return self._json(state)
        finally:
            conn.close()

    # -- faltantes ignorados -----------------------------------------------
    def missing_ignore(self, body, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                if body.get("group_key") and body.get("finish"):
                    result = groups.ignore_group(
                        conn, body["group_key"], body["finish"], body.get("reason")
                    )
                else:
                    variant_id = self._variant_from_body(conn, body)
                    result = groups.ignore_variant(conn, variant_id, body.get("reason"))
            return self._json(result)
        finally:
            conn.close()

    def missing_restore(self, body, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                if body.get("group_key") and body.get("finish"):
                    result = groups.restore_group(conn, body["group_key"], body["finish"])
                else:
                    variant_id = self._variant_from_body(conn, body)
                    result = groups.restore_variant(conn, variant_id)
            return self._json(result)
        finally:
            conn.close()

    def missing_restore_group(self, body, **_):
        conn = self.conn()
        try:
            gk = (body.get("group_key") or "").strip()
            if not gk:
                raise ValueError("Falta group_key")
            with db.transaction(conn):
                result = groups.restore_group_all(conn, gk)
            return self._json(result)
        finally:
            conn.close()

    def missing_ignored(self, query, **_):
        conn = self.conn()
        try:
            per_page = _int(query.get("per_page"), _int(query.get("limit"), 100))
            page = _int(query.get("page"), 1)
            data = groups.list_ignored_groups(
                conn,
                limit=per_page,
                offset=max(0, (page - 1) * per_page),
                q=query.get("q"),
                set_code=query.get("set"),
                finish=query.get("finish"),
                language=query.get("language"),
                color=query.get("color"),
                card_type=query.get("type"),
                cmc_min=query.get("cmc_min"),
                cmc_max=query.get("cmc_max"),
            )
            return self._json(data)
        finally:
            conn.close()

    # -- historico de valor y alertas ---------------------------------------
    def value_history(self, query, **_):
        conn = self.conn()
        try:
            raw = query.get("days")
            days: int | None = 90
            if raw:
                days = None if str(raw).lower() in ("all", "todo", "0", "-1") else _int(raw, 90)
            return self._json(history.value_history(conn, days=days))
        finally:
            conn.close()

    def alerts_list(self, **_):
        conn = self.conn()
        try:
            items = alerts.list_alerts(conn)
            return self._json({"items": items, "total": len(items),
                               "summary": alerts.alerts_summary(conn)})
        finally:
            conn.close()

    def alerts_create(self, body, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                alert = alerts.create_alert(
                    conn,
                    body.get("group_key"),
                    body.get("finish"),
                    body.get("max_price"),
                )
            return self._json(alert, 201)
        finally:
            conn.close()

    def alerts_delete(self, id, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                before_max = self._max_activity(conn)
                ok = alerts.delete_alert(conn, int(id))
                after_max = self._max_activity(conn) if ok else before_max
            if not ok:
                return self._json({"error": "Alerta no encontrada"}, 404)
            payload = {"ok": True}
            if after_max > before_max:
                payload["activity_id"] = after_max
            return self._json(payload)
        finally:
            conn.close()

    def alerts_ack(self, id, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                alert = alerts.ack_alert(conn, int(id))
            if not alert:
                return self._json({"error": "Alerta no encontrada"}, 404)
            return self._json(alert)
        finally:
            conn.close()

    # -- listas ------------------------------------------------------------
    def lists_all(self, **_):
        conn = self.conn()
        try:
            return self._json({"items": lists.list_lists(conn)})
        finally:
            conn.close()

    def lists_create(self, body, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                created = lists.create_list(conn, body.get("name"), body.get("description"))
            return self._json(created, 201)
        finally:
            conn.close()

    def lists_update(self, id, body, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                updated = lists.rename_list(
                    conn, int(id), body.get("name"), body.get("description")
                )
            if not updated:
                return self._json({"error": "Lista no encontrada"}, 404)
            return self._json(updated)
        finally:
            conn.close()

    def lists_delete(self, id, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                before_max = self._max_activity(conn)
                ok = lists.delete_list(conn, int(id))
                after_max = self._max_activity(conn) if ok else before_max
            if not ok:
                return self._json({"error": "Lista no encontrada"}, 404)
            payload = {"ok": True}
            if after_max > before_max:
                payload["activity_id"] = after_max
            return self._json(payload)
        finally:
            conn.close()

    def lists_items(self, id, **_):
        conn = self.conn()
        try:
            target = lists.get_list(conn, int(id))
            if not target:
                return self._json({"error": "Lista no encontrada"}, 404)
            return self._json({"list": target, "items": lists.list_items(conn, int(id))})
        finally:
            conn.close()

    def lists_add_item(self, id, body, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                variant_id = self._variant_from_body(conn, body)
                item = lists.add_item(
                    conn,
                    int(id),
                    variant_id,
                    quantity=int(body.get("quantity") or 1),
                    notes=body.get("notes"),
                )
            return self._json(item, 201)
        finally:
            conn.close()

    def lists_update_item(self, id, body, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                item = lists.update_item(
                    conn, int(id), quantity=body.get("quantity"), notes=body.get("notes")
                )
            if not item:
                return self._json({"error": "Elemento no encontrado"}, 404)
            return self._json(item)
        finally:
            conn.close()

    def lists_delete_item(self, id, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                before_max = self._max_activity(conn)
                ok = lists.delete_item(conn, int(id))
                after_max = self._max_activity(conn) if ok else before_max
            if not ok:
                return self._json({"error": "Elemento no encontrado"}, 404)
            payload = {"ok": True}
            if after_max > before_max:
                payload["activity_id"] = after_max
            return self._json(payload)
        finally:
            conn.close()

    def lists_move_item(self, id, body, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                result = lists.move_item(
                    conn,
                    int(id),
                    int(body.get("to_list_id") or 0),
                    body.get("quantity"),
                )
            return self._json(result)
        finally:
            conn.close()

    def lists_move_to_collection(self, id, body, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                result = lists.move_item_to_collection(
                    conn,
                    int(id),
                    quantity=body.get("quantity"),
                    condition=body.get("condition") or "near_mint",
                )
            return self._json(result)
        finally:
            conn.close()

    def lists_export(self, id, **_):
        conn = self.conn()
        try:
            target = lists.get_list(conn, int(id))
            if not target:
                return self._json({"error": "Lista no encontrada"}, 404)
            text = transfer.export_list_csv(conn, int(id))
            safe = "".join(ch for ch in target["name"] if ch.isalnum() or ch in "-_ ").strip()
            return self._csv(text, f"lista-{safe or id}.csv")
        finally:
            conn.close()

    # -- import / export ---------------------------------------------------
    def export_collection(self, query, **_):
        fmt = (query.get("format") or "").strip().lower()
        repeated = _truthy(query.get("repeated"))
        own = fmt in ("", "own", "propio", "ffmtg", "ff-mtg", "default")
        conn = self.conn()
        try:
            if own and not repeated:
                return self._csv(transfer.export_collection_csv(conn), "coleccion.csv")
            result = exports.export_cards(
                conn, "own" if own else fmt, scope="collection", repeated=repeated
            )
        finally:
            conn.close()
        headers = None
        if result["warnings"]:
            headers = {"X-Export-Warnings": " | ".join(result["warnings"])}
        return self._csv(result["text"], result["filename"], headers)

    def export_lists(self, **_):
        conn = self.conn()
        try:
            return self._csv(transfer.export_list_items_csv(conn), "listas.csv")
        finally:
            conn.close()

    def export_ignored(self, **_):
        conn = self.conn()
        try:
            return self._csv(transfer.export_ignored_csv(conn), "ignoradas.csv")
        finally:
            conn.close()

    def export_zip(self, **_):
        conn = self.conn()
        try:
            return self._binary(transfer.export_zip(conn), "application/zip", "ff-mtg-copia.zip")
        finally:
            conn.close()

    def import_collection(self, body, **_):
        conn = self.conn()
        try:
            text = body.get("csv")
            if not text:
                raise ValueError("Falta el contenido CSV")
            backup_path = backup.backup_before_write("import-collection", conn=conn)
            stats = transfer.import_collection_csv(conn, text, mode=body.get("mode") or "merge")
            stats["backup"] = str(backup_path) if backup_path else None
            stats["destination"] = "coleccion"
            return self._json(stats)
        finally:
            conn.close()

    def import_list(self, body, **_):
        conn = self.conn()
        try:
            text = body.get("csv")
            if not text:
                raise ValueError("Falta el contenido CSV")
            override = (body.get("override_list") or "").strip() or None
            backup_path = backup.backup_before_write("import-list", conn=conn)
            stats = transfer.import_list_items_csv(
                conn,
                text,
                default_list=body.get("list_name"),
                mode=body.get("mode") or "merge",
                override_list=override,
            )
            stats["backup"] = str(backup_path) if backup_path else None
            stats["destination"] = f"lista:{override}" if override else "lista"
            return self._json(stats)
        finally:
            conn.close()

    def import_artcards(self, body, **_):
        conn = self.conn()
        try:
            text = body.get("csv")
            if not text:
                raise ValueError("Falta el contenido CSV")
            backup_path = backup.backup_before_write("import-artcards", conn=conn)
            stats = transfer.import_artcards_csv(
                conn, text, mode=body.get("mode") or "merge"
            )
            stats["backup"] = str(backup_path) if backup_path else None
            stats["destination"] = "artcards"
            return self._json(stats)
        finally:
            conn.close()

    def import_zip(self, body, **_):
        import base64

        conn = self.conn()
        try:
            raw = body.get("zip_base64")
            if not raw:
                raise ValueError("Falta el ZIP (zip_base64)")
            try:
                data = base64.b64decode(raw)
            except Exception as exc:
                raise ValueError("El ZIP no está bien codificado en base64") from exc
            backup_path = backup.backup_before_write("import-zip", conn=conn)
            result = transfer.import_zip(conn, data, mode=body.get("mode") or "merge")
            result["backup"] = str(backup_path) if backup_path else None
            return self._json(result)
        finally:
            conn.close()

    def collection_list(self, query, **_):
        conn = self.conn()
        try:
            data = groups.collection_groups(
                conn,
                q=query.get("q"),
                set_code=query.get("set"),
                finish=query.get("finish"),
                language=query.get("language"),
                rarity=query.get("rarity"),
                kind=query.get("kind"),
                sort=query.get("sort", "name"),
                page=_int(query.get("page"), 1),
                per_page=_int(query.get("per_page"), 60),
                repeated=_truthy(query.get("repeated")),
                color=query.get("color"),
                card_type=query.get("type"),
                cmc_min=query.get("cmc_min"),
                cmc_max=query.get("cmc_max"),
                include_art=not query.get("kind"),
            )
            return self._json(data)
        finally:
            conn.close()

    def group_detail(self, gk, **_):
        conn = self.conn()
        try:
            data = groups.group_detail(conn, gk)
            if not data:
                return self._json({"error": "Grupo no encontrado"}, 404)
            return self._json(data)
        finally:
            conn.close()

    def missing_list(self, query, **_):
        conn = self.conn()
        try:
            data = groups.missing_groups(
                conn,
                target_quantity=_int(
                    query.get("target"), _int(self.settings.get("missing_target_quantity"), 1)
                ),
                q=query.get("q"),
                set_code=query.get("set"),
                finish=query.get("finish"),
                language=query.get("language"),
                rarity=query.get("rarity"),
                kind=query.get("kind"),
                sort=query.get("sort", "name"),
                page=_int(query.get("page"), 1),
                per_page=_int(query.get("per_page"), 100),
                include_ignored=str(query.get("include_ignored", "")).lower()
                in ("1", "true", "yes"),
                color=query.get("color"),
                card_type=query.get("type"),
                cmc_min=query.get("cmc_min"),
                cmc_max=query.get("cmc_max"),
                include_art=not query.get("kind"),
            )
            return self._json(data)
        finally:
            conn.close()

    def missing_export(self, query, **_):
        fmt = (query.get("format") or "").strip().lower()
        if fmt and fmt not in ("own", "propio", "ffmtg", "ff-mtg", "default"):
            conn = self.conn()
            try:
                result = exports.export_cards(
                    conn, fmt, scope="missing",
                    target_quantity=_int(query.get("target"), 1),
                )
            finally:
                conn.close()
            headers = None
            if result["warnings"]:
                headers = {"X-Export-Warnings": " | ".join(result["warnings"])}
            return self._csv(result["text"], result["filename"], headers)
        conn = self.conn()
        try:
            data = groups.missing_groups(
                conn,
                target_quantity=_int(query.get("target"), 1),
                q=query.get("q"),
                set_code=query.get("set"),
                finish=query.get("finish"),
                language=query.get("language"),
                rarity=query.get("rarity"),
                kind=query.get("kind"),
                page=1,
                per_page=100000,
                color=query.get("color"),
                card_type=query.get("type"),
                cmc_min=query.get("cmc_min"),
                cmc_max=query.get("cmc_max"),
                include_art=not query.get("kind"),
            )
            lines = [
                "group_key,Set code,Collector number,Name,Finish,Languages,Rarity,Price EUR,Owned"
            ]
            for item in data["items"]:
                name = (item["name"] or "").replace('"', '""')
                price = "" if item["price_eur"] is None else f"{item['price_eur']:.2f}"
                langs = "|".join(item["languages"])
                finishes = "|".join(item.get("missing_finishes") or [])
                lines.append(
                    f'"{item["group_key"]}",{item["set_code"]},{item["collector_number"]},'
                    f'"{name}","{finishes}","{langs}",{item["rarity"] or ""},'
                    f"{price},0"
                )
            return self._csv("\n".join(lines) + "\n", "faltantes.csv")
        finally:
            conn.close()

    def card_detail(self, sid, **_):
        conn = self.conn()
        try:
            data = collection.card_detail(conn, sid)
            if not data:
                return self._json({"error": "Carta no encontrada"}, 404)
            return self._json(data)
        finally:
            conn.close()

    def price_compare(self, query, **_):
        sid = query.get("scryfall_id")
        if not sid:
            raise ValueError("Falta el parametro scryfall_id")
        conn = self.conn()
        try:
            return self._json(collection.price_comparison(conn, sid))
        finally:
            conn.close()

    def artcards_list(self, query, **_):
        conn = self.conn()
        try:
            owned_raw = query.get("owned")
            owned = None
            if owned_raw not in (None, "", "all"):
                owned = str(owned_raw).lower() in ("1", "true", "yes")
            rows = artcards.list_artcards(
                conn, status=query.get("status"), q=query.get("q"), owned=owned
            )
            return self._json({"total": len(rows), "items": rows})
        finally:
            conn.close()

    def artcards_owned(self, id, body, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                row = artcards.update_artcard(conn, int(id), owned=bool(body.get("owned")))
            if not row:
                return self._json({"error": "Art card no encontrada"}, 404)
            return self._json(row)
        finally:
            conn.close()

    def artcards_detail(self, id, **_):
        conn = self.conn()
        try:
            row = artcards.get_artcard(conn, int(id))
            if not row:
                return self._json({"error": "Art card no encontrada"}, 404)
            row["has_image"] = (
                artcards.catalog_image_url(
                    conn, row["set_code"], row["collector_number"], row["variant"]
                )
                is not None
            )
            row["image_url"] = f"/api/artcards/{id}/image?size=normal"
            return self._json(row)
        finally:
            conn.close()

    def artcards_image(self, id, query, **_):
        size = query.get("size") or "normal"
        if size not in ("small", "normal", "large"):
            raise ValueError("Tamano de imagen no valido")
        conn = self.conn()
        try:
            path = artcards.get_artcard_image(
                conn,
                int(id),
                size=size,
                allow_download=bool(self.settings.get("allow_image_download", True)),
                user_agent=self.settings.get("scryfall_user_agent"),
            )
        finally:
            conn.close()
        if not path or not path.exists():
            return self._json({"error": "Imagen no disponible"}, 404)
        content_type = {
            ".webp": "image/webp",
            ".png": "image/png",
        }.get(path.suffix.lower(), "image/jpeg")
        return 200, path.read_bytes(), {
            "Content-Type": content_type,
            "Cache-Control": "max-age=86400",
        }

    def seticon(self, code, **_):
        """Icono SVG del set, cacheado en data/cache/icons/<code>.svg."""
        import urllib.request

        code = (code or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9]+", code):
            raise ValueError("Codigo de set no valido")
        conn = self.conn()
        try:
            row = conn.execute(
                "SELECT icon_svg_uri FROM sets WHERE code = ?", (code,)
            ).fetchone()
        finally:
            conn.close()
        if not row or not row["icon_svg_uri"]:
            return self._json({"error": "Icono no disponible"}, 404)
        config.ensure_dirs()
        path = config.icon_cache_dir() / f"{code}.svg"
        if not path.exists() or path.stat().st_size == 0:
            if not bool(self.settings.get("allow_image_download", True)):
                return self._json({"error": "Icono no disponible"}, 404)
            ua = self.settings.get("scryfall_user_agent") or config.load_settings()["scryfall_user_agent"]
            req = urllib.request.Request(row["icon_svg_uri"], headers={"User-Agent": ua})
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    data = resp.read()
            except Exception:
                return self._json({"error": "Icono no disponible"}, 404)
            if not data or b"<svg" not in data[:400].lower():
                return self._json({"error": "Icono no disponible"}, 404)
            tmp = path.with_suffix(".svg.part")
            tmp.write_bytes(data)
            tmp.replace(path)
        return 200, path.read_bytes(), {
            "Content-Type": "image/svg+xml",
            "Cache-Control": "public, max-age=2592000",
        }

    def artcards_create(self, body, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                new_id = artcards.create_artcard(conn, **body)
            return self._json(artcards.get_artcard(conn, new_id), 201)
        finally:
            conn.close()

    def artcards_update(self, id, body, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                row = artcards.update_artcard(conn, int(id), **body)
            if not row:
                return self._json({"error": "Art card no encontrada"}, 404)
            return self._json(row)
        finally:
            conn.close()

    def artcards_export(self, query, **_):
        conn = self.conn()
        try:
            text = artcards.export_csv(conn, status=query.get("status"))
            return self._csv(text, "artcards_revision.csv")
        finally:
            conn.close()

    def artcards_candidates(self, query, **_):
        conn = self.conn()
        try:
            rows = artcards.catalog_candidates(conn, limit=_int(query.get("limit"), 200))
            return self._json({"total": len(rows), "items": rows})
        finally:
            conn.close()

    def artcards_from_catalog(self, id, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                new_id = artcards.add_from_catalog(conn, int(id))
            if new_id is None:
                return self._json({"error": "Art card de catalogo no encontrada"}, 404)
            return self._json(artcards.get_artcard(conn, new_id), 201)
        finally:
            conn.close()

    def artcards_populate(self, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                result = artcards.populate_review_from_catalog(conn)
            return self._json({"ok": True, **result})
        finally:
            conn.close()

    def inclusion_list(self, query, **_):
        conn = self.conn()
        try:
            where, params = "", {}
            if query.get("scope"):
                where = " WHERE scope = :scope"
                params["scope"] = query["scope"]
            rows = db.rows_to_dicts(
                conn.execute(
                    f"SELECT * FROM catalog_inclusion{where} "
                    "ORDER BY scope, COALESCE(set_code, scryfall_id)",
                    params,
                ).fetchall()
            )
            return self._json({"total": len(rows), "items": rows})
        finally:
            conn.close()

    def inclusion_set(self, body, **_):
        scope = body.get("scope")
        status = body.get("status")
        if scope not in ("set", "card"):
            raise ValueError("scope debe ser 'set' o 'card'")
        if status not in ("included", "excluded", "pending"):
            raise ValueError("status debe ser included/excluded/pending")
        conn = self.conn()
        try:
            with db.transaction(conn):
                if scope == "set":
                    code = (body.get("set_code") or "").lower()
                    if not code:
                        raise ValueError("Falta set_code")
                    conn.execute(
                        """INSERT INTO catalog_inclusion
                               (scope, set_code, status, reason, source, auto, decided_by, decided_at)
                           VALUES ('set', ?, ?, ?, 'usuario', 0, 'usuario', ?)
                           ON CONFLICT(set_code) WHERE scope='set' DO UPDATE SET
                               status=excluded.status, reason=excluded.reason,
                               source='usuario', auto=0, decided_by='usuario',
                               decided_at=excluded.decided_at""",
                        (
                            code,
                            status,
                            body.get("reason") or "decidido por el usuario",
                            db.now_iso(),
                        ),
                    )
                else:
                    sid = body.get("scryfall_id")
                    if not sid:
                        raise ValueError("Falta scryfall_id")
                    catalog.record_card_inclusion(
                        conn,
                        sid,
                        status,
                        body.get("reason") or "decidido por el usuario",
                        "usuario",
                        auto=False,
                        decided_by="usuario",
                    )
            return self._json({"ok": True})
        finally:
            conn.close()

    def sync_status(self, **_):
        return self._json(self.sync_state)

    def sync_log(self, query, **_):
        conn = self.conn()
        try:
            rows = db.rows_to_dicts(
                conn.execute(
                    "SELECT * FROM sync_log ORDER BY id DESC LIMIT ?",
                    (_int(query.get("limit"), 20),),
                ).fetchall()
            )
            return self._json({"items": rows})
        finally:
            conn.close()

    # -- cobertura, candidatas y copias de seguridad ------------------------
    def coverage_get(self, **_):
        conn = self.conn()
        try:
            return self._json(coverage.build_coverage(conn))
        finally:
            conn.close()

    def coverage_markdown(self, **_):
        conn = self.conn()
        try:
            text = coverage.render_markdown(coverage.build_coverage(conn))
            return self._csv(text, "coverage.md")
        finally:
            conn.close()

    def coverage_report(self, **_):
        conn = self.conn()
        try:
            path = coverage.write_report(conn)
            return self._json({"ok": True, "path": path})
        finally:
            conn.close()

    def candidates_list(self, query, **_):
        conn = self.conn()
        try:
            rows = catalog.list_candidates(
                conn, status=query.get("status", "pending"), limit=_int(query.get("limit"), 500)
            )
            return self._json({"total": len(rows), "items": rows})
        finally:
            conn.close()

    def candidates_promote(self, id, **_):
        conn = self.conn()
        try:
            client = ScryfallClient(
                user_agent=self.settings.get("scryfall_user_agent"),
                timeout=int(self.settings.get("http_timeout", 30)),
            )
            with db.transaction(conn):
                row = catalog.promote_candidate(conn, int(id), client=client)
            if not row:
                return self._json({"error": "Candidata no encontrada"}, 404)
            return self._json({"ok": True, "candidate": row})
        finally:
            conn.close()

    def candidates_dismiss(self, id, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                ok = catalog.dismiss_candidate(conn, int(id))
            if not ok:
                return self._json({"error": "Candidata no encontrada"}, 404)
            return self._json({"ok": True})
        finally:
            conn.close()

    def backups_list(self, **_):
        settings = config.load_settings()
        return self._json({
            "items": backup.list_backups(),
            "extra_dir": settings.get("backup_extra_dir") or "",
            "last_extra": backup.last_extra(),
        })

    # -- historial (deshacer / rehacer) --------------------------------------
    def activity_list(self, query, **_):
        conn = self.conn()
        try:
            return self._json(
                activity.list_activity(conn, limit=_int(query.get("limit"), 50))
            )
        finally:
            conn.close()

    def activity_undo(self, id, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                result = activity.undo(conn, int(id))
                history.snapshot_value(conn)
            return self._json({"ok": True, **result})
        finally:
            conn.close()

    def activity_redo(self, id, **_):
        conn = self.conn()
        try:
            with db.transaction(conn):
                result = activity.redo(conn, int(id))
                history.snapshot_value(conn)
            return self._json({"ok": True, **result})
        finally:
            conn.close()

    # -- compartir y comparar ------------------------------------------------
    def share_html(self, query, **_):
        scope = (query.get("scope") or "collection").strip().lower()
        conn = self.conn()
        try:
            text = share.build_share_html(conn, scope=scope)
        finally:
            conn.close()
        return (
            200,
            text.encode("utf-8"),
            {
                "Content-Type": "text/html; charset=utf-8",
                "Content-Disposition": f'attachment; filename="{share.share_filename(scope)}"',
            },
        )

    def compare(self, body, **_):
        text = body.get("csv")
        if not text:
            raise ValueError("Falta el contenido CSV")
        save_list = (body.get("save_list") or "").strip() or None
        conn = self.conn()
        try:
            with db.transaction(conn):
                result = share.compare_csv(conn, text, save_list=save_list)
            return self._json(result)
        finally:
            conn.close()

    # -- ajustes y backup extra ----------------------------------------------
    def _settings_payload(self, settings: dict, restart_required: bool = False) -> dict:
        server = getattr(self, "http_server", None)
        bound_host = None
        port = int(settings.get("port", 8765))
        if server is not None:
            try:
                bound_host = str(server.server_address[0])
                port = int(server.server_address[1])
            except Exception:
                bound_host = None
        ip = lan_ip()
        return {
            "backup_extra_dir": settings.get("backup_extra_dir") or "",
            "new_sets_check": bool(settings.get("new_sets_check", True)),
            "new_sets_check_hours": int(settings.get("new_sets_check_hours", 24)),
            "allow_lan": bool(settings.get("allow_lan", False)),
            "lan_ip": ip,
            "lan_url": f"http://{ip}:{port}/" if ip else None,
            "bound_host": bound_host,
            "lan_active": bound_host in ("0.0.0.0", "::"),
            "restart_required": bool(restart_required),
        }

    def settings_get(self, **_):
        return self._json(self._settings_payload(config.load_settings()))

    def settings_patch(self, body, **_):
        allowed = {"backup_extra_dir", "new_sets_check", "new_sets_check_hours", "allow_lan"}
        patch = {k: v for k, v in body.items() if k in allowed}
        if not patch:
            raise ValueError("No hay ajustes que guardar")
        if "backup_extra_dir" in patch:
            patch["backup_extra_dir"] = str(patch["backup_extra_dir"] or "").strip()
        if "new_sets_check" in patch:
            patch["new_sets_check"] = bool(patch["new_sets_check"])
        if "new_sets_check_hours" in patch:
            try:
                patch["new_sets_check_hours"] = max(1, int(patch["new_sets_check_hours"]))
            except (TypeError, ValueError):
                raise ValueError("Horas de comprobación no válidas")
        if "allow_lan" in patch:
            patch["allow_lan"] = bool(patch["allow_lan"])
        before = config.load_settings()
        settings = config.save_settings(patch)
        self.settings = settings
        # El socket no se puede reabrir en caliente: si cambia allow_lan hay que reiniciar.
        restart_required = bool(before.get("allow_lan", False)) != bool(settings.get("allow_lan", False))
        payload = self._settings_payload(settings, restart_required=restart_required)
        payload["ok"] = True
        return self._json(payload)

    def server_restart(self, body, **_):
        """Relanza el proceso del servidor (para aplicar allow_lan / host)."""
        server = getattr(self, "http_server", None)
        if server is None:
            raise ValueError("El reinicio solo está disponible con el servidor HTTP en marcha")
        try:
            port = int(server.server_address[1])
        except Exception:
            raise ValueError("No se pudo leer el puerto del servidor")
        env = dict(os.environ)
        env["FFMTG_RESTART_CHILD"] = "1"
        args = [sys.executable, "-m", "app.cli", "serve", "--port", str(port)]
        kwargs: dict = {
            "cwd": str(config.BASE_DIR),
            "env": env,
            "close_fds": True,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
        try:
            subprocess.Popen(args, **kwargs)
        except Exception as exc:
            raise ValueError(f"No se pudo relanzar el servidor: {exc}")
        # El nuevo proceso reintenta el bind unos segundos; este se apaga despues.
        threading.Timer(0.8, server.shutdown).start()
        return self._json({"ok": True, "restarting": True, "port": port})

    def backup_extra_test(self, body, **_):
        path = body.get("dir") if "dir" in body else None
        return self._json(backup.test_extra_dir(path))

    # -- sets nuevos de Final Fantasy ----------------------------------------
    def sets_check(self, **_):
        conn = self.conn()
        try:
            client = ScryfallClient(
                user_agent=self.settings.get("scryfall_user_agent"),
                timeout=int(self.settings.get("http_timeout", 30)),
            )
            result = newsets.detect_new_sets(conn, client)
            return self._json(result)
        finally:
            conn.close()

    # -- curacion y bulk ---------------------------------------------------
    def curation_get(self, query, **_):
        conn = self.conn()
        try:
            data = curation.summary(conn)
            limit = _int(query.get("limit"), 500)
            clauses, params = "", {}
            if query.get("decision"):
                clauses = " WHERE decision = :decision"
                params["decision"] = query["decision"]
            rows = db.rows_to_dicts(
                conn.execute(
                    f"""SELECT * FROM curation_decision{clauses}
                        ORDER BY set_code, CAST(collector_number AS INTEGER), name
                        LIMIT :limit""",
                    {**params, "limit": limit},
                ).fetchall()
            )
            data["items"] = rows
            return self._json(data)
        finally:
            conn.close()

    def curation_csv(self, query, **_):
        conn = self.conn()
        try:
            text = curation.export_csv(conn, status=query.get("decision"))
            return self._csv(text, "curation.csv")
        finally:
            conn.close()

    def curation_run(self, body, **_):
        conn = self.conn()
        try:
            client = ScryfallClient(
                user_agent=self.settings.get("scryfall_user_agent"),
                timeout=int(self.settings.get("http_timeout", 30)),
            )
            with db.transaction(conn):
                rules = curation.apply_curated_rules(conn, client)
            with db.transaction(conn):
                candidates = curation.curate_candidates(conn, client=client)
            path = curation.export_csv(conn)
            return self._json(
                {"ok": True, "rules": rules, "candidates": candidates, "csv": path,
                 "summary": curation.summary(conn)}
            )
        finally:
            conn.close()

    def bulk_status(self, **_):
        meta = bulk.local_meta()
        return self._json(
            {
                "downloaded": meta is not None,
                "meta": meta,
                "scan": (bulk.bulk_dir() / "ff_scan.json").exists(),
            }
        )

    # -- precios automaticos -----------------------------------------------
    def auto_update_prices(self, hours: int | None = None):
        """Actualiza precios si toca. Devuelve el resultado o None."""
        conn = self.conn()
        try:
            if not prices.is_due(conn, hours):
                return None
            client = ScryfallClient(
                user_agent=self.settings.get("scryfall_user_agent"),
                timeout=int(self.settings.get("http_timeout", 30)),
                collection_delay=float(self.settings.get("collection_delay", 1.0)),
            )
            return prices.maybe_auto_update(conn, client, hours)
        finally:
            conn.close()

    def sync_catalog(self, body, **_):
        if not self._start_sync("catalog", body):
            return self._json({"error": "Ya hay una sincronizacion en marcha"}, 409)
        return self._json({"ok": True, "started": "catalog"}, 202)

    def sync_prices(self, body, **_):
        if not self._start_sync("prices", body):
            return self._json({"error": "Ya hay una sincronizacion en marcha"}, 409)
        return self._json({"ok": True, "started": "prices"}, 202)

    def import_csv(self, body, **_):
        raw_path = body.get("path") or str(DEFAULT_CSV)
        path = self._safe_csv_path(raw_path)
        if not path.exists():
            raise ValueError(f"No existe el CSV: {path}")
        conn = self.conn()
        try:
            stats = importer.import_csv(conn, path)
            with db.transaction(conn):
                artcards.flag_artcard_ownership(conn)
            return self._json({"ok": True, "path": str(path), "stats": stats})
        finally:
            conn.close()

    def image(self, sid, query, **_):
        size = query.get("size") or self.settings.get("image_size", "normal")
        if size not in images.SIZES:
            raise ValueError("Tamano de imagen no valido")
        face = query.get("face") or "front"
        if face not in ("front", "back"):
            raise ValueError("Cara no valida")
        conn = self.conn()
        try:
            path = images.get_image(
                conn,
                sid,
                size=size,
                allow_download=bool(self.settings.get("allow_image_download", True)),
                user_agent=self.settings.get("scryfall_user_agent"),
                face=face,
            )
        finally:
            conn.close()
        if not path or not path.exists():
            return self._json({"error": "Imagen no disponible"}, 404)
        ctype = "image/png" if path.suffix == ".png" else "image/jpeg"
        return 200, path.read_bytes(), {"Content-Type": ctype, "Cache-Control": "max-age=86400"}

    def images_prefetch(self, body, **_):
        """Calienta en segundo plano las imagenes de la pagina visible.

        No bloquea la respuesta ni recorre el catalogo: solo los IDs que manda
        la UI (tope `images.PREFETCH_LIMIT`).
        """
        size = body.get("size") or "normal"
        if size not in images.SIZES:
            raise ValueError("Tamano de imagen no valido")
        ids = body.get("scryfall_ids") or body.get("ids") or []
        if isinstance(ids, str):
            ids = [s.strip() for s in ids.split(",") if s.strip()]
        if not isinstance(ids, list):
            raise ValueError("scryfall_ids debe ser una lista")
        result = images.prefetch(
            self.db_path,
            [str(sid) for sid in ids],
            size=size,
            allow_download=bool(self.settings.get("allow_image_download", True)),
            user_agent=self.settings.get("scryfall_user_agent"),
        )
        return self._json({"ok": True, **result})

    def images_download_all(self, body, **_):
        """Descarga en segundo plano TODAS las imagenes (app 100% offline)."""
        if not bool(self.settings.get("allow_image_download", True)):
            raise ValueError("Las descargas de imagen estan desactivadas")
        sizes = body.get("sizes") or ("small", "normal", "large")
        if isinstance(sizes, str):
            sizes = [s.strip() for s in sizes.split(",") if s.strip()]
        sizes = tuple(s for s in sizes if s in images.SIZES) or (
            "small", "normal", "large"
        )
        result = images.download_all(
            self.db_path,
            sizes=sizes,
            user_agent=self.settings.get("scryfall_user_agent"),
        )
        return self._json({"ok": True, **result})

    def images_download_status(self, **_):
        return self._json(images.download_all_status())

    def demo_data(self, body, **_):
        """Carga una coleccion de ejemplo (datos de prueba). Exige la frase DEMO."""
        if str(body.get("confirm") or "").strip() != "DEMO":
            raise ValueError("Escribe DEMO para confirmar la carga de los datos de prueba")
        conn = self.conn()
        try:
            backup_path = backup.backup_before_write("demo-data", conn=conn)
            with db.transaction(conn):
                result = demo.load_demo_data(
                    conn,
                    days=int(body.get("days") or 120),
                    max_cards=int(body.get("cards") or 260),
                    replace=not bool(body.get("keep")),
                )
            result["backup"] = str(backup_path) if backup_path else None
            return self._json(result)
        finally:
            conn.close()

    # -- sincronizacion en segundo plano -----------------------------------
    def _start_sync(self, kind: str, body: dict) -> bool:
        with self._sync_lock:
            if self.sync_state.get("running"):
                return False
            self.sync_state = {
                "running": True,
                "kind": kind,
                "message": "Arrancando...",
                "progress": 0,
                "started_at": db.now_iso(),
            }
        thread = threading.Thread(
            target=self._run_sync, args=(kind, dict(body)), daemon=True
        )
        thread.start()
        return True

    def _run_sync(self, kind: str, body: dict) -> None:
        conn = self.conn()
        try:
            client = ScryfallClient(
                user_agent=self.settings.get("scryfall_user_agent"),
                delay=float(self.settings.get("request_delay", 0.12)),
                timeout=int(self.settings.get("http_timeout", 30)),
            )
            set_codes = body.get("sets") or None
            if isinstance(set_codes, str):
                set_codes = [s.strip() for s in set_codes.split(",") if s.strip()]

            def progress(message: str, stats: dict) -> None:
                self.sync_state.update(
                    {"message": message, "progress": stats.get("cards", 0)}
                )

            if kind == "catalog":
                stats = catalog.sync_catalog(
                    conn,
                    client,
                    set_codes=set_codes,
                    limit_per_set=body.get("limit_per_set"),
                    include_groups=body.get("include_groups", True),
                    include_watched=body.get("include_watched", True),
                    progress=progress,
                )
                with db.transaction(conn):
                    artcards.flag_artcard_ownership(conn)
                # Las artes AFIN normales (sin firma) viven en CardTrader.
                try:
                    artcards.import_cardtrader_images(
                        conn, self.settings.get("scryfall_user_agent")
                    )
                except Exception:
                    pass
            else:
                stats = prices.sync_prices(conn, client, set_codes=set_codes, progress=progress)

            self.sync_state.update(
                {"running": False, "message": "Terminado", "result": stats}
            )
        except Exception as exc:
            traceback.print_exc()
            self.sync_state.update({"running": False, "message": f"Error: {exc}"})
        finally:
            conn.close()

    # -- seguridad ---------------------------------------------------------
    def _safe_csv_path(self, raw: str) -> Path:
        """Solo se permiten CSV dentro de la carpeta del proyecto."""
        candidate = Path(raw).expanduser()
        try:
            resolved = candidate.resolve()
        except OSError:
            raise ValueError("Ruta no valida")
        allowed_root = config.BASE_DIR.parent.resolve()
        if allowed_root not in resolved.parents and resolved != allowed_root:
            raise ValueError("Solo se permiten CSV dentro de la carpeta del proyecto")
        if resolved.suffix.lower() != ".csv":
            raise ValueError("El fichero debe ser .csv")
        return resolved


# --------------------------------------------------------------------------
# Servidor HTTP
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "ff-mtg/0.1"
    protocol_version = "HTTP/1.1"

    def do_GET(self):  # noqa: N802
        self._dispatch("GET")

    def do_POST(self):  # noqa: N802
        self._dispatch("POST")

    def do_PATCH(self):  # noqa: N802
        self._dispatch("PATCH")

    def do_DELETE(self):  # noqa: N802
        self._dispatch("DELETE")

    def log_message(self, fmt, *args):  # silencio: no ensuciar la consola
        pass

    def _dispatch(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}

        if path.startswith("/api/"):
            body = {}
            length = _int(self.headers.get("Content-Length"), 0)
            if length:
                raw = self.rfile.read(length)
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else {}
                except json.JSONDecodeError:
                    self._send(400, {"error": "JSON no valido"})
                    return
            status, payload, headers = self.server.api.handle(method, path, query, body)
            self._send(status, payload, headers)
            return

        self._serve_static(path)

    def _serve_static(self, path: str) -> None:
        if path in ("/", ""):
            path = "/index.html"
        if path.startswith("/static/"):
            path = path[len("/static"):]
        target = (config.WEB_DIR / path.lstrip("/")).resolve()
        if config.WEB_DIR.resolve() not in target.parents and target != config.WEB_DIR.resolve():
            self._send(403, {"error": "Prohibido"})
            return
        if not target.exists() or not target.is_file():
            self._send(404, {"error": "No encontrado"})
            return
        # Tipos explicitos para la PWA (mimetypes no conoce .webmanifest).
        explicit = STATIC_CONTENT_TYPES.get(target.suffix.lower())
        ctype = explicit or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in (
            "application/javascript", "application/json", "application/manifest+json"
        ):
            if "charset" not in ctype:
                ctype += "; charset=utf-8"
        # Politica de cache: iconos con cache razonable; el resto, revalidacion.
        cache_control = "no-cache"
        if path.startswith("/icons/"):
            cache_control = "public, max-age=86400"
        stat = target.stat()
        etag = f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'
        last_modified = formatdate(stat.st_mtime, usegmt=True)

        # Revalidacion: el navegador guarda el fichero y solo vuelve a pedirlo
        # con If-None-Match / If-Modified-Since. Si no cambio, 304 sin cuerpo.
        if self._static_not_modified(etag, stat.st_mtime):
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Last-Modified", last_modified)
            self.send_header("Cache-Control", cache_control)
            self.end_headers()
            return

        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("ETag", etag)
        self.send_header("Last-Modified", last_modified)
        if path == "/sw.js":
            self.send_header("Service-Worker-Allowed", "/")
        self.end_headers()
        self.wfile.write(data)

    def _static_not_modified(self, etag: str, mtime: float) -> bool:
        inm = self.headers.get("If-None-Match")
        if inm:
            candidates = [t.strip() for t in inm.split(",")]
            return etag in candidates or "*" in candidates
        ims = self.headers.get("If-Modified-Since")
        if ims:
            try:
                since = parsedate_to_datetime(ims)
            except (TypeError, ValueError):
                return False
            if since is None:
                return False
            if since.tzinfo is None:
                since = since.replace(tzinfo=timezone.utc)
            return int(mtime) <= int(since.timestamp())
        return False

    def _send(self, status: int, payload, headers: dict | None = None) -> None:
        headers = headers or {}
        if isinstance(payload, bytes):
            data = payload
            headers.setdefault("Content-Type", "application/octet-stream")
        else:
            data = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            headers.setdefault("Content-Type", "application/json; charset=utf-8")
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


#: Content-Types explicitos para estaticos de la PWA.
STATIC_CONTENT_TYPES = {
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}


def lan_ip() -> str | None:
    """IP local del equipo en la red (None si no se puede averiguar)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.3)
            sock.connect(("10.255.255.255", 1))
            ip = sock.getsockname()[0]
    except OSError:
        return None
    if not ip or ip.startswith("127."):
        return None
    return ip


def effective_host(settings: dict, host: str | None = None) -> str:
    """Host de escucha: `allow_lan` -> 0.0.0.0; si no, host/127.0.0.1."""
    if host:
        return host
    if settings.get("allow_lan"):
        return "0.0.0.0"
    return settings.get("host", "127.0.0.1")


def create_server(host: str, port: int, api: Api | None = None) -> ThreadingHTTPServer:
    api = api or Api()
    server = ThreadingHTTPServer((host, port), Handler)
    server.api = api  # type: ignore[attr-defined]
    api.http_server = server  # type: ignore[attr-defined]
    return server


def _bind_with_retry(host: str, port: int, api: Api):
    """Crea el servidor; si es un proceso relanzado, reintenta unos segundos."""
    attempts = 25 if os.environ.get("FFMTG_RESTART_CHILD") == "1" else 1
    last_error: Exception | None = None
    for index in range(attempts):
        try:
            return create_server(host, port, api)
        except OSError as exc:
            last_error = exc
            if index + 1 < attempts:
                time.sleep(0.4)
    raise last_error if last_error else RuntimeError("No se pudo abrir el puerto")


def serve(host: str | None = None, port: int | None = None, open_browser: bool = False) -> None:
    settings = config.load_settings()
    host = effective_host(settings, host)
    port = int(port or settings.get("port", 8765))
    config.ensure_dirs()
    api = Api(settings=settings)
    server = _bind_with_retry(host, port, api)
    url = f"http://{host}:{port}/"
    print(f"ff-mtg escuchando en {url}  (Ctrl+C para parar)")
    if host in ("0.0.0.0", "::"):
        ip = lan_ip()
        if ip:
            print(f"Red local (LAN): http://{ip}:{port}/  (sin autenticacion: solo red de confianza)")
        else:
            print("Red local (LAN) activada, pero no se pudo detectar la IP del equipo.")

    # Actualizacion de precios al arrancar: solo si toca y avisando por consola.
    if settings.get("prices_auto_update", True):
        def _auto_prices() -> None:
            try:
                if not prices.is_due(api.conn(), settings.get("prices_auto_update_hours", 24)):
                    return
                print("Precios: han pasado más de "
                      f"{settings.get('prices_auto_update_hours', 24)} h, actualizando en segundo plano...")
                stats = api.auto_update_prices()
                if stats:
                    print(f"Precios actualizados: {stats['cards']} cartas, "
                          f"{stats['batches']} lotes, {stats['not_found']} no encontradas.")
            except Exception as exc:  # nunca impedir el arranque
                print(f"Precios: no se pudo actualizar ({exc})")

        threading.Thread(target=_auto_prices, daemon=True).start()

    # Aviso de sets nuevos de Final Fantasy: como mucho una vez cada N horas.
    if settings.get("new_sets_check", True):
        def _check_new_sets() -> None:
            try:
                conn = api.conn()
                try:
                    result = newsets.check_if_due(
                        conn,
                        ScryfallClient(
                            user_agent=settings.get("scryfall_user_agent"),
                            timeout=int(settings.get("http_timeout", 30)),
                        ),
                        hours=int(settings.get("new_sets_check_hours", 24)),
                        enabled=bool(settings.get("new_sets_check", True)),
                    )
                finally:
                    conn.close()
                if result and result.get("ok") and result.get("count"):
                    codes = ", ".join(item["code"] for item in result["new_sets"][:6])
                    print(f"Sets nuevos de Final Fantasy detectados: {result['count']} ({codes})")
            except Exception:
                pass  # sin red: silencio, no molestar

        threading.Thread(target=_check_new_sets, daemon=True).start()

    if open_browser:
        import webbrowser

        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nParando...")
    finally:
        server.server_close()
