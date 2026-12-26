# SPDX-License-Identifier: MIT
"""Precios Cardmarket en EUR a traves de Scryfall.

Aclaraciones importantes (para no prometer lo que no es):
  * Scryfall publica precios de Cardmarket con actualizacion **diaria**
    aproximada. NO son precios en tiempo real ni ofertas en vivo.
  * Cada impresion trae prices.eur (nonfoil), eur_foil y eur_etched.
  * Las impresiones no inglesas suelen venir SIN precio -> la app muestra N/D.
  * No se convierten divisas ni se estiman precios.

Sincronizacion: se usa **POST /cards/collection** en lotes de 75 IDs (limite y
rate limit documentados: 2/s). Nada de miles de peticiones individuales.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from . import alerts, backup, catalog, config, db, history

#: Maximo documentado por peticion en /cards/collection.
BATCH_SIZE = 75


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def sync_prices(
    conn, client, batch_size: int = BATCH_SIZE, progress=None, set_codes=None
) -> dict:
    """Refresca precios del catalogo con /cards/collection por lotes.

    `set_codes` permite limitar la actualizacion a unos sets (auditoria y
    pruebas); sin el se actualiza todo el catalogo.
    """
    catalog.seed_inclusion(conn)
    backup_path = backup.backup_before_write("prices", conn=conn)
    where = "WHERE is_stub = 0"
    params: list = []
    if set_codes:
        codes = [str(c).strip().lower() for c in set_codes if str(c).strip()]
        if codes:
            where += f" AND lower(set_code) IN ({','.join('?' * len(codes))})"
            params.extend(codes)
    ids = [
        row["scryfall_id"]
        for row in conn.execute(
            f"SELECT scryfall_id FROM printings {where} "
            "ORDER BY set_code, collector_number_sort",
            params,
        )
    ]
    stats = {
        "printings": len(ids),
        "batches": 0,
        "cards": 0,
        "variants_updated": 0,
        "not_found": 0,
        "backup": str(backup_path) if backup_path else None,
        "errors": [],
    }
    log_id = db.log_start(conn, "prices", f"{len(ids)} impresiones en lotes de {batch_size}")

    for index in range(0, len(ids), batch_size):
        batch = ids[index : index + batch_size]
        number = index // batch_size + 1
        if progress:
            progress(f"Lote {number} ({len(batch)} IDs)...", stats)
        try:
            response = client.collection(batch, batch_size=batch_size)
            for card in response.get("data") or []:
                sid = card.get("id")
                if not sid:
                    continue
                stats["variants_updated"] += catalog.apply_prices(
                    conn, sid, card.get("prices") or {}
                )
                stats["cards"] += 1
            stats["not_found"] += len(response.get("not_found") or [])
        except Exception as exc:
            # Un lote malo no aborta la sincronizacion.
            stats["errors"].append(f"lote {number}: {exc}")
        stats["batches"] += 1

    db.set_meta(conn, "prices_last_sync", db.now_iso())
    # Historico del dia (precios por variante + valor de la coleccion) y alertas.
    snap = history.snapshot(conn, prices=True)
    stats["history"] = {"day": snap["day"], "prices": snap["prices"]}
    stats["alerts_triggered"] = alerts.evaluate_alerts(conn)["triggered"]
    db.log_finish(
        conn,
        log_id,
        "ok" if not stats["errors"] else "partial",
        f"{stats['cards']} cartas en {stats['batches']} lotes",
        stats,
    )
    return stats


def refresh_from_cache(conn) -> dict:
    """Recalcula precios desde el raw_json ya guardado (util sin conexion)."""
    stats = {"printings": 0, "variants_updated": 0}
    rows = conn.execute(
        "SELECT scryfall_id, raw_json FROM printings WHERE raw_json IS NOT NULL AND is_stub=0"
    ).fetchall()
    for row in rows:
        try:
            card = json.loads(row["raw_json"])
        except (TypeError, json.JSONDecodeError):
            continue
        stats["variants_updated"] += catalog.apply_prices(
            conn, row["scryfall_id"], card.get("prices") or {}
        )
        stats["printings"] += 1
    db.set_meta(conn, "prices_last_sync", db.now_iso())
    snap = history.snapshot(conn, prices=True)
    stats["history"] = {"day": snap["day"], "prices": snap["prices"]}
    stats["alerts_triggered"] = alerts.evaluate_alerts(conn)["triggered"]
    return stats


def is_due(conn, hours: int | None = None) -> bool:
    """True si han pasado las horas configuradas desde la ultima sincronizacion."""
    settings = config.load_settings()
    hours = int(hours if hours is not None else settings.get("prices_auto_update_hours", 24))
    last = _parse_iso(db.get_meta(conn, "prices_last_sync"))
    if last is None:
        return True
    age_hours = (datetime.now(timezone.utc) - last).total_seconds() / 3600
    return age_hours >= hours


def maybe_auto_update(conn, client, hours: int | None = None) -> dict | None:
    """Actualiza precios al arrancar SOLO si toca y esta activado.

    Devuelve el resultado de la sincronizacion o None si no habia que hacer nada.
    """
    settings = config.load_settings()
    if not settings.get("prices_auto_update", True):
        return None
    if not is_due(conn, hours):
        return None
    return sync_prices(conn, client)
