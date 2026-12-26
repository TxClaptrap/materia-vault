# SPDX-License-Identifier: MIT
"""Listas personalizadas (Vender, Repetidas, Imposibles...).

Son independientes de la coleccion: mover ejemplares entre listas **no** cambia
la propiedad ni los faltantes. Borrar una lista borra sus asignaciones, nunca
las cartas de la coleccion.
"""

from __future__ import annotations

import sqlite3

from . import activity, db


def _clean_name(name: str | None) -> str:
    text = (name or "").strip()
    if not text:
        raise ValueError("El nombre de la lista no puede estar vacio")
    if len(text) > 80:
        raise ValueError("El nombre de la lista es demasiado largo (máximo 80)")
    return text


def create_list(conn, name: str, description: str | None = None) -> dict:
    name = _clean_name(name)
    now = db.now_iso()
    try:
        cur = conn.execute(
            "INSERT INTO custom_lists (name, description, created_at, updated_at) VALUES (?,?,?,?)",
            (name, description, now, now),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"Ya existe una lista llamada '{name}'") from exc
    list_id = int(cur.lastrowid)
    result = get_list(conn, list_id)
    activity_id = activity.record(
        conn,
        "list_create",
        f"Lista creada: {name}",
        before={"custom_lists": []},
        after={
            "custom_lists": activity.snapshot(conn, "custom_lists", "id = :id", {"id": list_id}),
            "custom_list_items": [],
        },
    )
    if activity_id:
        result["activity_id"] = activity_id
    return result


def get_list(conn, list_id: int) -> dict | None:
    row = conn.execute(
        """SELECT l.*, COALESCE(SUM(i.quantity),0) AS units,
                  COUNT(i.id) AS items
           FROM custom_lists l
           LEFT JOIN custom_list_items i ON i.list_id = l.id
           WHERE l.id = ?
           GROUP BY l.id""",
        (list_id,),
    ).fetchone()
    return dict(row) if row else None


def list_lists(conn) -> list[dict]:
    return db.rows_to_dicts(
        conn.execute(
            """SELECT l.*, COALESCE(SUM(i.quantity),0) AS units,
                      COUNT(i.id) AS items
               FROM custom_lists l
               LEFT JOIN custom_list_items i ON i.list_id = l.id
               GROUP BY l.id
               ORDER BY l.name COLLATE NOCASE"""
        ).fetchall()
    )


def rename_list(conn, list_id: int, name: str | None = None, description: str | None = None) -> dict | None:
    current = conn.execute("SELECT * FROM custom_lists WHERE id=?", (list_id,)).fetchone()
    if not current:
        return None
    before = activity.snapshot(conn, "custom_lists", "id = :id", {"id": list_id})
    fields: dict = {"updated_at": db.now_iso()}
    if name is not None:
        fields["name"] = _clean_name(name)
    if description is not None:
        fields["description"] = description
    assignments = ", ".join(f"{k} = :{k}" for k in fields)
    try:
        conn.execute(
            f"UPDATE custom_lists SET {assignments} WHERE id = :id",
            {**fields, "id": list_id},
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"Ya existe una lista llamada '{fields.get('name')}'") from exc
    result = get_list(conn, list_id)
    after = activity.snapshot(conn, "custom_lists", "id = :id", {"id": list_id})
    new_name = (result or {}).get("name") or fields.get("name") or current["name"]
    activity_id = activity.record(
        conn,
        "list_rename",
        f"Lista renombrada: {current['name']} → {new_name}",
        before={"custom_lists": before},
        after={"custom_lists": after},
    )
    if activity_id and result is not None:
        result["activity_id"] = activity_id
    return result


def delete_list(conn, list_id: int, log: bool = True) -> bool:
    current = conn.execute("SELECT name FROM custom_lists WHERE id=?", (list_id,)).fetchone()
    before_lists = activity.snapshot(conn, "custom_lists", "id = :id", {"id": list_id})
    before_items = activity.snapshot(conn, "custom_list_items", "list_id = :lid", {"lid": list_id})
    cur = conn.execute("DELETE FROM custom_lists WHERE id=?", (list_id,))
    if not cur.rowcount:
        return False
    if log:
        activity.record(
            conn,
            "list_delete",
            f"Lista borrada: {current['name'] if current else list_id} "
            f"({len(before_items)} elemento(s))",
            before={"custom_lists": before_lists, "custom_list_items": before_items},
            after={"custom_lists": [], "custom_list_items": []},
        )
    return True


def list_items(conn, list_id: int) -> list[dict]:
    return db.rows_to_dicts(
        conn.execute(
            """SELECT i.id AS item_id, i.quantity, i.notes, i.created_at,
                      v.id AS variant_id, v.finish, v.language, v.price_eur,
                      p.scryfall_id, p.name, p.set_code, p.set_name,
                      p.collector_number, p.collector_number_sort, p.rarity,
                      p.image_small, p.image_normal, p.is_token, p.is_emblem,
                      p.type_line, p.color_identity,
                      p.set_code || '|' || p.collector_number || '|' ||
                        COALESCE(p.oracle_id, '') AS group_key
               FROM custom_list_items i
               JOIN variants v ON v.id = i.variant_id
               JOIN printings p ON p.scryfall_id = v.scryfall_id
               WHERE i.list_id = ?
               ORDER BY p.name COLLATE NOCASE, p.set_code,
                        p.collector_number_sort, p.collector_number""",
            (list_id,),
        ).fetchall()
    )


def add_item(conn, list_id: int, variant_id: int, quantity: int = 1, notes: str | None = None) -> dict:
    if not conn.execute("SELECT 1 FROM custom_lists WHERE id=?", (list_id,)).fetchone():
        raise ValueError("La lista no existe")
    quantity = max(1, int(quantity))
    sel = "list_id = :lid AND variant_id = :vid"
    sel_params = {"lid": list_id, "vid": variant_id}
    before = activity.snapshot(conn, "custom_list_items", sel, sel_params)
    now = db.now_iso()
    existing = conn.execute(
        "SELECT id FROM custom_list_items WHERE list_id=? AND variant_id=?",
        (list_id, variant_id),
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE custom_list_items SET quantity = quantity + ?, updated_at=? WHERE id=?",
            (quantity, now, existing["id"]),
        )
        item_id = int(existing["id"])
    else:
        cur = conn.execute(
            """INSERT INTO custom_list_items
                   (list_id, variant_id, quantity, notes, created_at, updated_at)
               VALUES (?,?,?,?,?,?)""",
            (list_id, variant_id, quantity, notes, now, now),
        )
        item_id = int(cur.lastrowid)
    result = get_item(conn, item_id)
    after = activity.snapshot(conn, "custom_list_items", sel, sel_params)
    list_row = conn.execute("SELECT name FROM custom_lists WHERE id=?", (list_id,)).fetchone()
    activity_id = activity.record(
        conn,
        "list_item_add",
        f"Añadida ×{quantity} a lista «{list_row['name'] if list_row else list_id}»: "
        f"{activity.describe_variant(conn, variant_id)}",
        before={"custom_list_items": before},
        after={"custom_list_items": after},
    )
    if activity_id and result is not None:
        result["activity_id"] = activity_id
    return result


def get_item(conn, item_id: int) -> dict | None:
    row = conn.execute(
        """SELECT i.*, v.finish, v.language, p.name, p.scryfall_id, p.set_code
           FROM custom_list_items i
           JOIN variants v ON v.id = i.variant_id
           JOIN printings p ON p.scryfall_id = v.scryfall_id
           WHERE i.id = ?""",
        (item_id,),
    ).fetchone()
    return dict(row) if row else None


def update_item(conn, item_id: int, quantity: int | None = None, notes: str | None = None) -> dict | None:
    row = conn.execute("SELECT id FROM custom_list_items WHERE id=?", (item_id,)).fetchone()
    if not row:
        return None
    before = activity.snapshot(conn, "custom_list_items", "id = :id", {"id": item_id})
    fields: dict = {"updated_at": db.now_iso()}
    if quantity is not None:
        fields["quantity"] = max(1, int(quantity))
    if notes is not None:
        fields["notes"] = notes
    assignments = ", ".join(f"{k} = :{k}" for k in fields)
    conn.execute(
        f"UPDATE custom_list_items SET {assignments} WHERE id = :id",
        {**fields, "id": item_id},
    )
    result = get_item(conn, item_id)
    after = activity.snapshot(conn, "custom_list_items", "id = :id", {"id": item_id})
    activity_id = activity.record(
        conn,
        "list_item_update",
        f"Editado elemento de lista: {result['name'] if result else item_id}",
        before={"custom_list_items": before},
        after={"custom_list_items": after},
    )
    if activity_id and result is not None:
        result["activity_id"] = activity_id
    return result


def delete_item(conn, item_id: int, log: bool = True) -> bool:
    before = activity.snapshot(conn, "custom_list_items", "id = :id", {"id": item_id})
    item = get_item(conn, item_id)
    cur = conn.execute("DELETE FROM custom_list_items WHERE id=?", (item_id,))
    if not cur.rowcount:
        return False
    if log and before:
        activity.record(
            conn,
            "list_item_delete",
            f"Quitada de la lista: {item['name'] if item else item_id}",
            before={"custom_list_items": before},
            after={"custom_list_items": []},
        )
    return True


def move_item_to_collection(
    conn,
    item_id: int,
    quantity: int | None = None,
    condition: str = "near_mint",
) -> dict:
    """Mueve ejemplares de una lista a la colección en UNA transacción.

    - Suma `quantity` a `collection_items`.
    - Descuenta lo mismo de `custom_list_items` (borra la fila si llega a 0).
    - Si algo falla, no se aplica nada (lo garantiza el llamador con
      `db.transaction`).
    """
    from . import collection_ops

    item = conn.execute(
        "SELECT * FROM custom_list_items WHERE id = ?", (item_id,)
    ).fetchone()
    if not item:
        raise ValueError("El elemento no existe")

    total = int(item["quantity"])
    move = total if quantity is None else int(quantity)
    if move <= 0:
        raise ValueError("La cantidad debe ser mayor que 0")
    if move > total:
        raise ValueError(f"Solo hay {total} ejemplar(es) en la lista")

    variant_id = int(item["variant_id"])
    if not conn.execute("SELECT 1 FROM variants WHERE id=?", (variant_id,)).fetchone():
        raise ValueError("La variante ya no existe")

    list_before = activity.snapshot(conn, "custom_list_items", "id = :id", {"id": item_id})
    coll_sel = "variant_id = :vid AND condition = :cond AND counts_as_owned = 1"
    coll_params = {"vid": variant_id, "cond": condition}
    coll_before = activity.snapshot(conn, "collection_items", coll_sel, coll_params)

    added = collection_ops.add_to_collection(
        conn, variant_id, quantity=move, condition=condition, log=False
    )

    now = db.now_iso()
    if move >= total:
        conn.execute("DELETE FROM custom_list_items WHERE id = ?", (item_id,))
        remaining = 0
    else:
        conn.execute(
            "UPDATE custom_list_items SET quantity = quantity - ?, updated_at = ? WHERE id = ?",
            (move, now, item_id),
        )
        remaining = total - move

    list_after = activity.snapshot(conn, "custom_list_items", "id = :id", {"id": item_id})
    coll_after = activity.snapshot(conn, "collection_items", coll_sel, coll_params)
    result = {
        "moved": move,
        "remaining": remaining,
        "list_id": int(item["list_id"]),
        "variant_id": variant_id,
        "owned": added["owned"],
        "item_id": item_id if remaining else None,
    }
    activity_id = activity.record(
        conn,
        "list_move_to_collection",
        f"Movidas ×{move} de lista a colección: {activity.describe_variant(conn, variant_id)}",
        before={"custom_list_items": list_before, "collection_items": coll_before},
        after={"custom_list_items": list_after, "collection_items": coll_after},
    )
    if activity_id:
        result["activity_id"] = activity_id
    return result


def move_item(conn, item_id: int, to_list_id: int, quantity: int | None = None) -> dict:
    """Mueve un ejemplar (o parte) a otra lista. No toca la coleccion."""
    item = conn.execute(
        "SELECT * FROM custom_list_items WHERE id=?", (item_id,)
    ).fetchone()
    if not item:
        raise ValueError("El elemento no existe")
    if not conn.execute("SELECT 1 FROM custom_lists WHERE id=?", (to_list_id,)).fetchone():
        raise ValueError("La lista de destino no existe")
    if int(item["list_id"]) == int(to_list_id):
        raise ValueError("El elemento ya está en esa lista")

    total = int(item["quantity"])
    move = total if quantity is None else max(1, min(int(quantity), total))
    sel = "list_id IN (:a, :b) AND variant_id = :vid"
    sel_params = {"a": int(item["list_id"]), "b": int(to_list_id), "vid": int(item["variant_id"])}
    before = activity.snapshot(conn, "custom_list_items", sel, sel_params)
    now = db.now_iso()

    target = conn.execute(
        "SELECT id, quantity FROM custom_list_items WHERE list_id=? AND variant_id=?",
        (to_list_id, item["variant_id"]),
    ).fetchone()
    if target:
        conn.execute(
            "UPDATE custom_list_items SET quantity = quantity + ?, updated_at=? WHERE id=?",
            (move, now, target["id"]),
        )
    else:
        conn.execute(
            """INSERT INTO custom_list_items
                   (list_id, variant_id, quantity, notes, created_at, updated_at)
               VALUES (?,?,?,?,?,?)""",
            (to_list_id, item["variant_id"], move, item["notes"], now, now),
        )

    if move >= total:
        conn.execute("DELETE FROM custom_list_items WHERE id=?", (item_id,))
    else:
        conn.execute(
            "UPDATE custom_list_items SET quantity = quantity - ?, updated_at=? WHERE id=?",
            (move, now, item_id),
        )
    after = activity.snapshot(conn, "custom_list_items", sel, sel_params)
    result = {
        "moved": move,
        "from_list_id": int(item["list_id"]),
        "to_list_id": int(to_list_id),
        "variant_id": int(item["variant_id"]),
    }
    activity_id = activity.record(
        conn,
        "list_move",
        f"Movidas ×{move} a otra lista: {activity.describe_variant(conn, int(item['variant_id']))}",
        before={"custom_list_items": before},
        after={"custom_list_items": after},
    )
    if activity_id:
        result["activity_id"] = activity_id
    return result
