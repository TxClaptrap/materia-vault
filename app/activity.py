# SPDX-License-Identifier: MIT
"""Historial de acciones con opcion de deshacer / rehacer.

Cada accion guarda una foto "antes" y "despues" de las filas tocadas:

    {"tables": {"collection_items": {"before": [...], "after": [...]}, ...}}

Deshacer restaura la foto `before`; rehacer restaura la foto `after`. Para
restaurar se borran las filas con esos `id` (en orden hijas-primero) y se
insertan las de la foto (padres-primero), conservando los ids originales.

Las importaciones y el reset de coleccion NO se registran: para eso estan las
copias de seguridad previas.
"""

from __future__ import annotations

import json

from . import db

#: Tablas restaurables, en orden de borrado (hijas antes que padres).
_RESTORE_TABLES = (
    "custom_list_items",
    "custom_lists",
    "collection_items",
    "ignored_groups",
    "artcard_review",
    "price_alerts",
)

MAX_LIMIT = 200


def snapshot(conn, table: str, where: str, params: dict | tuple = ()) -> list[dict]:
    """Filas actuales de `table` que cumplen `where` (foto completa)."""
    if table not in _RESTORE_TABLES:
        raise ValueError(f"Tabla no soportada en el historial: {table}")
    rows = conn.execute(f"SELECT * FROM {table} WHERE {where}", params).fetchall()
    return [dict(row) for row in rows]


def record(
    conn,
    kind: str,
    summary: str,
    before: dict[str, list[dict]] | None = None,
    after: dict[str, list[dict]] | None = None,
) -> int | None:
    """Guarda una accion reversible. Devuelve su id o None si no cambio nada."""
    tables: dict[str, dict] = {}
    for table in sorted(set(before or {}) | set(after or {}), key=_table_rank):
        b = [dict(row) for row in (before or {}).get(table, [])]
        a = [dict(row) for row in (after or {}).get(table, [])]
        if b == a:
            continue
        tables[table] = {"before": b, "after": a}
    if not tables:
        return None
    payload = json.dumps({"tables": tables}, ensure_ascii=False, default=str)
    cur = conn.execute(
        "INSERT INTO activity_log(ts, kind, summary, undo_json, undone_at) VALUES (?,?,?,?,NULL)",
        (db.now_iso(), kind, summary, payload),
    )
    return int(cur.lastrowid)


def _table_rank(table: str) -> int:
    try:
        return _RESTORE_TABLES.index(table)
    except ValueError:
        return len(_RESTORE_TABLES)


def describe_variant(conn, variant_id: int) -> str:
    """Texto corto de una variante para los resumenes del historial."""
    row = conn.execute(
        """SELECT p.name AS name, p.set_code AS set_code,
                  p.collector_number AS number, v.finish AS finish
           FROM variants v
           JOIN printings p ON p.scryfall_id = v.scryfall_id
           WHERE v.id = ?""",
        (variant_id,),
    ).fetchone()
    if not row:
        return f"variante {variant_id}"
    return f"{row['name']} · {str(row['set_code'] or '').upper()} {row['number']} · {row['finish']}"


def _public(row) -> dict:
    data = dict(row)
    data.pop("undo_json", None)
    undo = row["undo_json"] if "undo_json" in row.keys() else None
    data["undoable"] = bool(undo)
    data["undone"] = bool(data.get("undone_at"))
    return data


def get_activity(conn, activity_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM activity_log WHERE id = ?", (activity_id,)).fetchone()
    return _public(row) if row else None


def list_activity(conn, limit: int = 50) -> dict:
    limit = max(1, min(MAX_LIMIT, int(limit)))
    rows = conn.execute(
        "SELECT * FROM activity_log ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    total = conn.execute("SELECT COUNT(*) AS n FROM activity_log").fetchone()["n"]
    return {"items": [_public(r) for r in rows], "total": total, "limit": limit}


def _restore_side(conn, tables: dict, side: str) -> int:
    for table in _RESTORE_TABLES:
        data = tables.get(table)
        if not data:
            continue
        ids = {
            row["id"]
            for row in (data.get("before") or []) + (data.get("after") or [])
            if "id" in row
        }
        if ids:
            marks = ",".join("?" * len(ids))
            conn.execute(f"DELETE FROM {table} WHERE id IN ({marks})", list(ids))
    restored = 0
    for table in reversed(_RESTORE_TABLES):
        data = tables.get(table)
        if not data:
            continue
        for row in data.get(side) or []:
            cols = list(row.keys())
            marks = ",".join(f":{c}" for c in cols)
            conn.execute(
                f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({marks})",
                row,
            )
            restored += 1
    return restored


def _load(conn, activity_id: int):
    row = conn.execute("SELECT * FROM activity_log WHERE id = ?", (activity_id,)).fetchone()
    if not row:
        raise ValueError("Esa acción ya no existe en el historial")
    if not row["undo_json"]:
        raise ValueError("Esa acción no se puede deshacer")
    return row


def undo(conn, activity_id: int) -> dict:
    """Aplica la foto 'before' y marca la accion como deshecha."""
    row = _load(conn, activity_id)
    if row["undone_at"]:
        raise ValueError("Esa acción ya se deshizo")
    tables = json.loads(row["undo_json"]).get("tables") or {}
    restored = _restore_side(conn, tables, "before")
    conn.execute(
        "UPDATE activity_log SET undone_at = ? WHERE id = ?", (db.now_iso(), activity_id)
    )
    return {
        "id": activity_id,
        "restored": restored,
        "summary": row["summary"],
        "activity": get_activity(conn, activity_id),
    }


def redo(conn, activity_id: int) -> dict:
    """Reaplica la foto 'after' de una accion deshecha."""
    row = _load(conn, activity_id)
    if not row["undone_at"]:
        raise ValueError("Esa acción no está deshecha")
    tables = json.loads(row["undo_json"]).get("tables") or {}
    restored = _restore_side(conn, tables, "after")
    conn.execute("UPDATE activity_log SET undone_at = NULL WHERE id = ?", (activity_id,))
    return {
        "id": activity_id,
        "restored": restored,
        "summary": row["summary"],
        "activity": get_activity(conn, activity_id),
    }
