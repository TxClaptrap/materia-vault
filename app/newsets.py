# SPDX-License-Identifier: MIT
"""Aviso de sets nuevos relacionados con Final Fantasy.

Se consulta `/sets` de Scryfall (UNA peticion) y se buscan sets que:
  * tengan "Final Fantasy" en el nombre, o
  * cuelguen de `fin`, `fic` o `fca` (parent_set_code),

y que no esten ya en nuestra base de datos (tabla `sets` o `printings`).

El ultimo chequeo y su resultado se guardan en `meta`. Al arrancar se comprueba
solo si han pasado las horas configuradas (`new_sets_check_hours`, 24 por
defecto); si la comprobacion esta desactivada (`new_sets_check: false`) o no hay
red, se calla y no se interrumpe nada.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from . import db

_FF_PARENTS = {"fin", "fic", "fca"}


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


def is_ff_set(data: dict) -> bool:
    name = (data.get("name") or "").lower()
    if "final fantasy" in name:
        return True
    parent = (data.get("parent_set_code") or "").strip().lower()
    return parent in _FF_PARENTS


def known_codes(conn) -> set[str]:
    codes = {r["code"] for r in conn.execute("SELECT code FROM sets")}
    codes |= {r["set_code"] for r in conn.execute("SELECT DISTINCT set_code FROM printings")}
    return {c for c in codes if c}


def detect_new_sets(conn, client) -> dict:
    """Consulta /sets y guarda el resultado. Sin red devuelve ok=False sin romper."""
    try:
        sets = client.sets()
    except Exception as exc:  # sin red: silencio, no error fatal
        return {"ok": False, "error": str(exc), "count": 0, "new_sets": [],
                "checked_at": None}
    known = known_codes(conn)
    found: list[dict] = []
    for data in sets or []:
        code = (data.get("code") or "").strip().lower()
        if not code or code in known:
            continue
        if not is_ff_set(data):
            continue
        found.append(
            {
                "code": code,
                "name": data.get("name"),
                "set_type": data.get("set_type"),
                "released_at": data.get("released_at"),
                "parent_set_code": data.get("parent_set_code"),
            }
        )
    found.sort(key=lambda s: s["code"])
    checked_at = db.now_iso()
    db.set_meta(conn, "new_sets_last_check", checked_at)
    db.set_meta(
        conn,
        "new_sets_last_result",
        json.dumps({"checked_at": checked_at, "count": len(found), "sets": found},
                   ensure_ascii=False),
    )
    return {"ok": True, "error": None, "count": len(found), "new_sets": found,
            "checked_at": checked_at}


def stored_result(conn) -> dict:
    """Ultimo resultado guardado (para el banner de Resumen, sin red)."""
    raw = db.get_meta(conn, "new_sets_last_result")
    empty = {"count": 0, "sets": [], "checked_at": None}
    if not raw:
        return empty
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return empty
    return {
        "count": int(data.get("count") or 0),
        "sets": data.get("sets") or [],
        "checked_at": data.get("checked_at"),
    }


def is_due(conn, hours: int = 24) -> bool:
    last = _parse_iso(db.get_meta(conn, "new_sets_last_check"))
    if last is None:
        return True
    age = (datetime.now(timezone.utc) - last).total_seconds() / 3600
    return age >= float(hours)


def check_if_due(conn, client, hours: int = 24, enabled: bool = True) -> dict | None:
    """Lanza la comprobacion solo si esta activada y ha pasado el tiempo."""
    if not enabled:
        return None
    if not is_due(conn, hours):
        return None
    return detect_new_sets(conn, client)
