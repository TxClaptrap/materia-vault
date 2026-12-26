# SPDX-License-Identifier: MIT
"""Historico de valor de la coleccion y de precios por variante.

Dos fotos diarias (una fila por dia, fecha local `YYYY-MM-DD`):

- `price_history(variant_id, day, price_eur)`: precio de cada variante con
  precio conocido. Se guarda al terminar `sync-prices` (o `refresh_from_cache`).
- `value_history(day, total_eur, nd_units, priced_units, collection_units)`:
  valor total de la coleccion. Se guarda al terminar `sync-prices` y cada vez
  que cambia la coleccion (anadir, quitar, resetear, importar), para que el
  histórico tenga el dia.

Scryfall solo publica precios del dia: **no hay historico retroactivo**. El
grafico empieza el primer dia que la app guarda una foto.
"""

from __future__ import annotations

from datetime import date, timedelta

from . import db


def today(day: date | None = None) -> str:
    """Dia local en formato YYYY-MM-DD."""
    return (day or date.today()).isoformat()


def collection_value(conn) -> dict:
    """Valor actual de la coleccion (solo ejemplares que cuentan como propiedad)."""
    row = conn.execute(
        """SELECT COALESCE(SUM(COALESCE(v.price_eur, 0) * ci.quantity), 0) AS total_eur,
                  COALESCE(SUM(CASE WHEN v.price_eur IS NULL THEN ci.quantity ELSE 0 END), 0)
                      AS nd_units,
                  COALESCE(SUM(CASE WHEN v.price_eur IS NOT NULL THEN ci.quantity ELSE 0 END), 0)
                      AS priced_units,
                  COALESCE(SUM(ci.quantity), 0) AS collection_units
           FROM collection_items ci
           JOIN variants v ON v.id = ci.variant_id
           WHERE ci.counts_as_owned = 1"""
    ).fetchone()
    return {
        "total_eur": round(row["total_eur"] or 0, 2),
        "nd_units": int(row["nd_units"] or 0),
        "priced_units": int(row["priced_units"] or 0),
        "collection_units": int(row["collection_units"] or 0),
    }


def snapshot_prices(conn, day: str | None = None) -> int:
    """Guarda el precio del dia de cada variante que tenga precio."""
    day = day or today()
    cur = conn.execute(
        """INSERT INTO price_history(variant_id, day, price_eur)
           SELECT id, ?, price_eur FROM variants
           WHERE price_eur IS NOT NULL
           ON CONFLICT(variant_id, day) DO UPDATE SET price_eur = excluded.price_eur""",
        (day,),
    )
    return int(cur.rowcount) if cur.rowcount and cur.rowcount > 0 else 0


def snapshot_value(conn, day: str | None = None) -> dict:
    """Guarda (o actualiza) el valor de la coleccion para el dia."""
    day = day or today()
    data = collection_value(conn)
    conn.execute(
        """INSERT INTO value_history
               (day, total_eur, nd_units, priced_units, collection_units)
           VALUES (?,?,?,?,?)
           ON CONFLICT(day) DO UPDATE SET
               total_eur = excluded.total_eur,
               nd_units = excluded.nd_units,
               priced_units = excluded.priced_units,
               collection_units = excluded.collection_units""",
        (
            day,
            data["total_eur"],
            data["nd_units"],
            data["priced_units"],
            data["collection_units"],
        ),
    )
    return {"day": day, **data}


def snapshot(conn, day: str | None = None, prices: bool = True) -> dict:
    """Foto completa: precios por variante (opcional) + valor de la coleccion."""
    day = day or today()
    value = snapshot_value(conn, day)
    saved = snapshot_prices(conn, day) if prices else 0
    return {"day": day, "value": value, "prices": saved}


def value_history(conn, days: int | None = 90) -> dict:
    """Puntos del histórico ordenados por dia.

    `days <= 0` o `None` devuelve todo. Si solo hay un dia, `single` es True
    (la UI lo avisa: el historico empieza hoy).
    """
    days_int = None
    if days is not None:
        try:
            days_int = int(days)
        except (TypeError, ValueError):
            days_int = None
    clause, params = "", {}
    if days_int is not None and days_int > 0:
        cutoff = (date.today() - timedelta(days=days_int)).isoformat()
        clause = "WHERE day >= :cutoff"
        params["cutoff"] = cutoff
    rows = db.rows_to_dicts(
        conn.execute(
            f"""SELECT day, total_eur, nd_units, priced_units, collection_units
                FROM value_history {clause} ORDER BY day""",
            params,
        ).fetchall()
    )
    for row in rows:
        row["total_eur"] = round(row["total_eur"] or 0, 2)
    return {
        "days": days_int,
        "count": len(rows),
        "first_day": rows[0]["day"] if rows else None,
        "last_day": rows[-1]["day"] if rows else None,
        "single": len(rows) == 1,
        "points": rows,
    }
