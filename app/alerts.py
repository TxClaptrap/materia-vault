# SPDX-License-Identifier: MIT
"""Alertas de precio: "avisame si esta impresion+acabado baja de X EUR".

Una sola alerta por grupo + acabado (`UNIQUE(group_key, finish)`). Estados:

- `waiting`: activa y aun no se ha alcanzado el precio objetivo.
- `triggered` ("saltada"): activa y el precio actual ya es <= max_price.
- `ack`: marcada como vista (`active = 0`); deja de vigilarse y no cuenta en el
  badge, pero se conserva en la lista con `triggered_at`.

El precio actual es el mismo que muestra la UI para ese acabado: el minimo de
las variantes del grupo con ese acabado (precio Cardmarket EUR de Scryfall).
"""

from __future__ import annotations

from . import activity, db
from .groups import GROUP_KEY_SQL

#: Acabados sobre los que se puede poner una alerta.
ALERT_FINISHES = ("nonfoil", "foil")


def _group_info(conn, group_key_value: str) -> dict:
    """Nombre, set, numero, rareza e imagen del grupo (prefiere ingles)."""
    row = conn.execute(
        f"""SELECT MIN(p.name) AS name, MIN(p.set_code) AS set_code,
                   MIN(p.set_name) AS set_name,
                   MIN(p.collector_number) AS collector_number,
                   MIN(p.rarity) AS rarity,
                   COALESCE(MIN(CASE WHEN v.language = 'en' THEN p.image_normal END),
                            MIN(p.image_normal)) AS image_normal,
                   COALESCE(MIN(CASE WHEN v.language = 'en' THEN p.scryfall_id END),
                            MIN(p.scryfall_id)) AS scryfall_id
            FROM variants v
            JOIN printings p ON p.scryfall_id = v.scryfall_id
            WHERE {GROUP_KEY_SQL} = ?""",
        (group_key_value,),
    ).fetchone()
    return dict(row) if row else {}


def current_price(conn, group_key_value: str, finish: str) -> float | None:
    row = conn.execute(
        f"""SELECT MIN(v.price_eur) AS price
            FROM variants v
            JOIN printings p ON p.scryfall_id = v.scryfall_id
            WHERE {GROUP_KEY_SQL} = ? AND v.finish = ?""",
        (group_key_value, finish),
    ).fetchone()
    if not row or row["price"] is None:
        return None
    return round(float(row["price"]), 2)


def _finish_exists(conn, group_key_value: str, finish: str) -> bool:
    row = conn.execute(
        f"""SELECT 1 FROM variants v
            JOIN printings p ON p.scryfall_id = v.scryfall_id
            WHERE {GROUP_KEY_SQL} = ? AND v.finish = ? LIMIT 1""",
        (group_key_value, finish),
    ).fetchone()
    return row is not None


def _status(active, triggered_at) -> str:
    if not active:
        return "ack"
    return "triggered" if triggered_at else "waiting"


def _enrich(conn, row: dict) -> dict:
    info = _group_info(conn, row["group_key"])
    price = current_price(conn, row["group_key"], row["finish"])
    status = _status(row["active"], row["triggered_at"])
    return {
        "id": row["id"],
        "group_key": row["group_key"],
        "finish": row["finish"],
        "max_price": round(float(row["max_price"]), 2),
        "active": bool(row["active"]),
        "triggered_at": row["triggered_at"],
        "created_at": row["created_at"],
        "status": status,
        "triggered": status == "triggered",
        "waiting": status == "waiting",
        "acknowledged": status == "ack",
        "current_price": price,
        "below_target": price is not None and price <= float(row["max_price"]),
        "name": info.get("name"),
        "set_code": info.get("set_code"),
        "set_name": info.get("set_name"),
        "collector_number": info.get("collector_number"),
        "rarity": info.get("rarity"),
        "image_normal": info.get("image_normal"),
        "scryfall_id": info.get("scryfall_id"),
    }


def get_alert(conn, alert_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM price_alerts WHERE id = ?", (alert_id,)).fetchone()
    return _enrich(conn, dict(row)) if row else None


def list_alerts(conn) -> list[dict]:
    rows = conn.execute(
        """SELECT * FROM price_alerts
           ORDER BY (active = 1 AND triggered_at IS NOT NULL) DESC,
                    active DESC, COALESCE(triggered_at, created_at) DESC, id DESC"""
    ).fetchall()
    return [_enrich(conn, dict(row)) for row in rows]


def alerts_for_group(conn, group_key_value: str) -> list[dict]:
    """Alertas de un grupo (para pintarlas en la ficha)."""
    rows = conn.execute(
        "SELECT * FROM price_alerts WHERE group_key = ? ORDER BY finish",
        (group_key_value,),
    ).fetchall()
    return [
        {
            "id": row["id"],
            "finish": row["finish"],
            "max_price": round(float(row["max_price"]), 2),
            "active": bool(row["active"]),
            "triggered_at": row["triggered_at"],
            "status": _status(row["active"], row["triggered_at"]),
        }
        for row in rows
    ]


def _trigger_if_reached(conn, alert_id: int) -> bool:
    row = conn.execute("SELECT * FROM price_alerts WHERE id = ?", (alert_id,)).fetchone()
    if not row or not row["active"] or row["triggered_at"]:
        return False
    price = current_price(conn, row["group_key"], row["finish"])
    if price is not None and price <= float(row["max_price"]):
        conn.execute(
            "UPDATE price_alerts SET triggered_at = ? WHERE id = ?",
            (db.now_iso(), alert_id),
        )
        return True
    return False


def create_alert(conn, group_key_value: str, finish: str, max_price) -> dict:
    """Crea o actualiza la alerta de un grupo + acabado y la evalua al momento."""
    group_key_value = (group_key_value or "").strip()
    finish = (finish or "").strip().lower()
    if not group_key_value:
        raise ValueError("Falta group_key")
    if finish not in ALERT_FINISHES:
        raise ValueError(f"Acabado no válido para alertas: {finish or '(vacío)'}")
    try:
        target = round(float(max_price), 2)
    except (TypeError, ValueError):
        raise ValueError("Precio objetivo no válido")
    if target <= 0:
        raise ValueError("El precio objetivo debe ser mayor que 0")
    if not _finish_exists(conn, group_key_value, finish):
        raise ValueError("Ese acabado no existe para esa impresión")

    now = db.now_iso()
    conn.execute(
        """INSERT INTO price_alerts(group_key, finish, max_price, active, triggered_at, created_at)
           VALUES (?,?,?,1,NULL,?)
           ON CONFLICT(group_key, finish) DO UPDATE SET
               max_price = excluded.max_price,
               active = 1,
               triggered_at = NULL""",
        (group_key_value, finish, target, now),
    )
    row = conn.execute(
        "SELECT id FROM price_alerts WHERE group_key = ? AND finish = ?",
        (group_key_value, finish),
    ).fetchone()
    alert_id = int(row["id"])
    _trigger_if_reached(conn, alert_id)
    return get_alert(conn, alert_id)


def delete_alert(conn, alert_id: int, log: bool = True) -> bool:
    """Borra una alerta. Si existia, deja una accion reversible en el historial."""
    before = activity.snapshot(conn, "price_alerts", "id = :id", {"id": alert_id})
    cur = conn.execute("DELETE FROM price_alerts WHERE id = ?", (alert_id,))
    if not cur.rowcount:
        return False
    if log and before:
        info = _group_info(conn, before[0]["group_key"])
        activity.record(
            conn,
            "alert_delete",
            f"Alerta de precio borrada: {info.get('name') or before[0]['group_key']} "
            f"({before[0]['finish']}, objetivo {before[0]['max_price']} €)",
            before={"price_alerts": before},
            after={"price_alerts": []},
        )
    return True


def ack_alert(conn, alert_id: int) -> dict | None:
    """Marca una alerta como vista: deja de vigilarse (active = 0)."""
    row = conn.execute("SELECT id FROM price_alerts WHERE id = ?", (alert_id,)).fetchone()
    if not row:
        return None
    conn.execute("UPDATE price_alerts SET active = 0 WHERE id = ?", (alert_id,))
    return get_alert(conn, alert_id)


def evaluate_alerts(conn) -> dict:
    """Revisa las alertas activas tras actualizar precios."""
    rows = conn.execute(
        "SELECT id FROM price_alerts WHERE active = 1 AND triggered_at IS NULL"
    ).fetchall()
    triggered = sum(1 for row in rows if _trigger_if_reached(conn, int(row["id"])))
    return {"checked": len(rows), "triggered": triggered}


def alerts_summary(conn) -> dict:
    row = conn.execute(
        """SELECT COUNT(*) AS total,
                  COALESCE(SUM(CASE WHEN active = 1 THEN 1 ELSE 0 END), 0) AS active,
                  COALESCE(SUM(CASE WHEN active = 1 AND triggered_at IS NOT NULL
                                    THEN 1 ELSE 0 END), 0) AS triggered
           FROM price_alerts"""
    ).fetchone()
    return {
        "total": int(row["total"] or 0),
        "active": int(row["active"] or 0),
        "triggered": int(row["triggered"] or 0),
    }
