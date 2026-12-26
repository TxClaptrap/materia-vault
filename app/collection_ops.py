# SPDX-License-Identifier: MIT
"""Operaciones de coleccion y de faltantes ignorados.

Regla de oro: TODO se hace por **variante** (Scryfall ID + acabado + idioma).
Una variante con >=1 copia no aparece en faltantes; la otra variante del mismo
print si puede aparecer.
"""

from __future__ import annotations

import json

from . import activity, db, history
from .variants import normalize_finish, normalize_language


def resolve_variant(
    conn, scryfall_id: str, finish: str, language: str, strict: bool = False
) -> int | None:
    """Devuelve el id de variante, creandola si la impresion existe y es valida.

    Valida contra la impresion real:
      * el acabado debe estar en `printings.finishes`;
      * el idioma debe coincidir con `printings.lang` (el Scryfall ID ya fija el
        idioma, asi que pedir 'ja' sobre una impresion 'en' es un error).

    Con `strict=True` lanza ValueError con el motivo; si no, devuelve None.
    """
    finish = normalize_finish(finish)
    language = normalize_language(language)
    row = conn.execute(
        "SELECT id FROM variants WHERE scryfall_id=? AND finish=? AND language=?",
        (scryfall_id, finish, language),
    ).fetchone()
    if row:
        return int(row["id"])

    printing = conn.execute(
        "SELECT finishes, lang FROM printings WHERE scryfall_id=?", (scryfall_id,)
    ).fetchone()
    if not printing:
        if strict:
            raise ValueError(f"Impresión desconocida: {scryfall_id}")
        return None

    try:
        finishes = json.loads(printing["finishes"] or "[]")
    except (TypeError, ValueError):
        finishes = []
    if finish not in finishes:
        if strict:
            disponibles = ", ".join(finishes) or "ninguno"
            raise ValueError(
                f"El acabado '{finish}' no está disponible para esa impresión "
                f"(disponibles: {disponibles})"
            )
        return None

    printing_lang = normalize_language(printing["lang"])
    if language != printing_lang:
        if strict:
            raise ValueError(
                f"El idioma '{language}' no corresponde a esa impresión (es '{printing_lang}')"
            )
        return None

    conn.execute(
        """INSERT INTO variants (scryfall_id, finish, language, created_at)
           VALUES (?,?,?,?)
           ON CONFLICT(scryfall_id, finish, language) DO NOTHING""",
        (scryfall_id, finish, language, db.now_iso()),
    )
    row = conn.execute(
        "SELECT id FROM variants WHERE scryfall_id=? AND finish=? AND language=?",
        (scryfall_id, finish, language),
    ).fetchone()
    return int(row["id"]) if row else None


def variant_state(conn, variant_id: int) -> dict:
    """Estado de una variante: propiedad, ignorada y si esta en faltantes."""
    owned = conn.execute(
        """SELECT COALESCE(SUM(quantity),0) AS q FROM collection_items
           WHERE variant_id=? AND counts_as_owned=1""",
        (variant_id,),
    ).fetchone()["q"]
    ignored = conn.execute(
        "SELECT reason FROM ignored_missing WHERE variant_id=?", (variant_id,)
    ).fetchone()
    return {
        "variant_id": variant_id,
        "owned": owned,
        "in_collection": owned > 0,
        "ignored": ignored is not None,
        "ignore_reason": ignored["reason"] if ignored else None,
    }


def add_to_collection(
    conn,
    variant_id: int,
    quantity: int = 1,
    condition: str = "near_mint",
    purchase_price: float | None = None,
    currency: str = "EUR",
    notes: str | None = None,
    log: bool = True,
) -> dict:
    """Suma copias a la coleccion. Si ya hay una fila igual, suma cantidad."""
    quantity = max(1, int(quantity))
    condition = (condition or "near_mint").strip() or "near_mint"
    sel = "variant_id = :vid AND condition = :cond AND counts_as_owned = 1"
    sel_params = {"vid": variant_id, "cond": condition}
    before = activity.snapshot(conn, "collection_items", sel, sel_params)
    price_row = conn.execute(
        "SELECT price_eur FROM variants WHERE id=?", (variant_id,)
    ).fetchone()
    current_price = price_row["price_eur"] if price_row else None
    existing = conn.execute(
        """SELECT id FROM collection_items
           WHERE variant_id=? AND condition=? AND counts_as_owned=1
           ORDER BY id LIMIT 1""",
        (variant_id, condition),
    ).fetchone()
    now = db.now_iso()
    if existing:
        conn.execute(
            "UPDATE collection_items SET quantity = quantity + ?, updated_at=?, "
            "price_at_add = COALESCE(price_at_add, ?) WHERE id=?",
            (quantity, now, current_price, existing["id"]),
        )
        item_id = int(existing["id"])
    else:
        cur = conn.execute(
            """INSERT INTO collection_items
                   (variant_id, quantity, condition, purchase_price, purchase_currency,
                    price_at_add, notes, counts_as_owned, source, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,1,'manual',?,?)""",
            (
                variant_id,
                quantity,
                condition,
                purchase_price,
                currency,
                current_price if current_price is not None else purchase_price,
                notes,
                now,
                now,
            ),
        )
        item_id = int(cur.lastrowid)
    # Si estaba ignorada, al añadirla deja de tener sentido ignorarla.
    conn.execute("DELETE FROM ignored_missing WHERE variant_id=?", (variant_id,))
    conn.execute(
        """DELETE FROM ignored_groups
           WHERE group_key = (
                   SELECT p.set_code || '|' || p.collector_number || '|' || COALESCE(p.oracle_id, '')
                   FROM variants v JOIN printings p ON p.scryfall_id = v.scryfall_id
                   WHERE v.id = ?)
             AND finish = (SELECT finish FROM variants WHERE id = ?)""",
        (variant_id, variant_id),
    )
    history.snapshot_value(conn)
    result = {"item_id": item_id, **variant_state(conn, variant_id)}
    if log:
        after = activity.snapshot(conn, "collection_items", sel, sel_params)
        activity_id = activity.record(
            conn,
            "collection_add",
            f"Añadida ×{quantity} a colección: {activity.describe_variant(conn, variant_id)}",
            before={"collection_items": before},
            after={"collection_items": after},
        )
        if activity_id:
            result["activity_id"] = activity_id
    return result


def update_item(
    conn,
    item_id: int,
    quantity: int | None = None,
    condition: str | None = None,
    notes: str | None = None,
    purchase_price: float | None = None,
) -> dict | None:
    row = conn.execute(
        "SELECT id, variant_id FROM collection_items WHERE id=?", (item_id,)
    ).fetchone()
    if not row:
        return None
    before = activity.snapshot(conn, "collection_items", "id = :id", {"id": item_id})
    fields: dict = {"updated_at": db.now_iso()}
    if quantity is not None:
        fields["quantity"] = max(1, int(quantity))
    if condition:
        fields["condition"] = condition.strip()
    if notes is not None:
        fields["notes"] = notes
    if purchase_price is not None:
        fields["purchase_price"] = purchase_price
    assignments = ", ".join(f"{k} = :{k}" for k in fields)
    conn.execute(
        f"UPDATE collection_items SET {assignments} WHERE id = :id",
        {**fields, "id": item_id},
    )
    history.snapshot_value(conn)
    after = activity.snapshot(conn, "collection_items", "id = :id", {"id": item_id})
    result = {"item_id": item_id, **variant_state(conn, int(row["variant_id"]))}
    activity_id = activity.record(
        conn,
        "collection_update",
        f"Editado ejemplar: {activity.describe_variant(conn, int(row['variant_id']))}",
        before={"collection_items": before},
        after={"collection_items": after},
    )
    if activity_id:
        result["activity_id"] = activity_id
    return result


def delete_item(conn, item_id: int) -> dict | None:
    row = conn.execute(
        "SELECT id, variant_id FROM collection_items WHERE id=?", (item_id,)
    ).fetchone()
    if not row:
        return None
    before = activity.snapshot(conn, "collection_items", "id = :id", {"id": item_id})
    conn.execute("DELETE FROM collection_items WHERE id=?", (item_id,))
    history.snapshot_value(conn)
    result = {"item_id": item_id, **variant_state(conn, int(row["variant_id"]))}
    activity_id = activity.record(
        conn,
        "collection_delete",
        f"Borrado ejemplar: {activity.describe_variant(conn, int(row['variant_id']))}",
        before={"collection_items": before},
        after={"collection_items": []},
    )
    if activity_id:
        result["activity_id"] = activity_id
    return result


def remove_variant(
    conn, variant_id: int, quantity: int | None = None, log: bool = True
) -> dict:
    """Quita copias de una variante (todas si quantity es None)."""
    before = activity.snapshot(conn, "collection_items", "variant_id = :vid", {"vid": variant_id})
    rows = conn.execute(
        """SELECT id, quantity FROM collection_items
           WHERE variant_id=? ORDER BY id""",
        (variant_id,),
    ).fetchall()
    remaining = None if quantity is None else max(0, int(quantity))
    for row in rows:
        if remaining is not None and remaining <= 0:
            break
        if remaining is None or remaining >= row["quantity"]:
            conn.execute("DELETE FROM collection_items WHERE id=?", (row["id"],))
            if remaining is not None:
                remaining -= row["quantity"]
        else:
            conn.execute(
                "UPDATE collection_items SET quantity = quantity - ?, updated_at=? WHERE id=?",
                (remaining, db.now_iso(), row["id"]),
            )
            remaining = 0
    history.snapshot_value(conn)
    result = variant_state(conn, variant_id)
    if log:
        after = activity.snapshot(conn, "collection_items", "variant_id = :vid", {"vid": variant_id})
        removed = sum(int(r["quantity"]) for r in before) - sum(int(r["quantity"]) for r in after)
        if removed > 0:
            activity_id = activity.record(
                conn,
                "collection_remove",
                f"Quitada(s) ×{removed} de colección: {activity.describe_variant(conn, variant_id)}",
                before={"collection_items": before},
                after={"collection_items": after},
            )
            if activity_id:
                result["activity_id"] = activity_id
    return result


def collection_items_for_variant(conn, variant_id: int) -> list[dict]:
    return db.rows_to_dicts(
        conn.execute(
            """SELECT id, quantity, condition, purchase_price, purchase_currency,
                      notes, added_at, source
               FROM collection_items WHERE variant_id=? ORDER BY id""",
            (variant_id,),
        ).fetchall()
    )


def reset_collection(conn) -> dict:
    """Vacía SOLO collection_items.

    Conserva listas, elementos de lista, artes, ignoradas, catálogo, precios y
    ajustes. El backup se hace ANTES, fuera de esta función.
    """
    row = conn.execute(
        "SELECT COUNT(*) AS items, COALESCE(SUM(quantity),0) AS units FROM collection_items"
    ).fetchone()
    conn.execute("DELETE FROM collection_items")
    history.snapshot_value(conn)
    return {"deleted_items": row["items"], "deleted_units": row["units"]}


# --------------------------------------------------------------------------
# Faltantes ignorados
# --------------------------------------------------------------------------
def ignore_missing(conn, variant_id: int, reason: str | None = None) -> dict:
    conn.execute(
        """INSERT INTO ignored_missing (variant_id, reason, created_at)
           VALUES (?,?,?)
           ON CONFLICT(variant_id) DO UPDATE SET reason=excluded.reason""",
        (variant_id, reason, db.now_iso()),
    )
    return variant_state(conn, variant_id)


def restore_missing(conn, variant_id: int) -> dict:
    conn.execute("DELETE FROM ignored_missing WHERE variant_id=?", (variant_id,))
    return variant_state(conn, variant_id)


def list_ignored(conn, limit: int = 500) -> list[dict]:
    rows = conn.execute(
        """SELECT i.variant_id, i.reason, i.created_at,
                  v.finish, v.language, v.price_eur,
                  p.scryfall_id, p.name, p.set_code, p.collector_number,
                  p.rarity, p.image_small, p.is_token, p.is_emblem
           FROM ignored_missing i
           JOIN variants v ON v.id = i.variant_id
           JOIN printings p ON p.scryfall_id = v.scryfall_id
           ORDER BY p.name COLLATE NOCASE
           LIMIT ?""",
        (limit,),
    ).fetchall()
    return db.rows_to_dicts(rows)
