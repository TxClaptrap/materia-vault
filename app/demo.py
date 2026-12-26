# SPDX-License-Identifier: MIT
"""Datos de prueba para que la app se pueda ver sin coleccion real.

Genera una coleccion de ejemplo **determinista** (misma semilla, mismo
resultado) a partir del catalogo ya sincronizado, con precios, historico de
valor, listas y alertas. No toca la red: todo sale de la base local.

Uso:
    python -m app.cli demo-data            # sustituye la coleccion actual
    python -m app.cli demo-data --keep     # anade encima de lo que haya
"""

from __future__ import annotations

import json
import random
from datetime import date, timedelta

from . import db
from .variants import price_for_finish

#: Precio base (EUR) por rareza: (minimo, maximo).
BASE_PRICE = {
    "mythic": (5.0, 28.0),
    "rare": (1.4, 9.0),
    "uncommon": (0.2, 1.3),
    "common": (0.05, 0.5),
    "special": (0.8, 6.0),
    "bonus": (0.4, 3.0),
}
DEFAULT_PRICE = (0.15, 2.0)

DEMO_LISTS = (
    ("Mazo de prueba", "Mazo de ejemplo con cartas de la coleccion de prueba."),
    ("Quiero comprar", "Cartas que faltan y me interesan para el proximo pedido."),
)


def _base_price(rarity: str | None) -> float:
    low, high = BASE_PRICE.get((rarity or "").lower(), DEFAULT_PRICE)
    return round(low + (high - low) * random.random(), 2)


def _walk_prices(final_price: float, days: int) -> list[float]:
    """Serie de precios hacia atras desde el precio actual (paseo aleatorio)."""
    series = [final_price]
    price = final_price
    for _ in range(days - 1):
        drift = random.uniform(-0.022, 0.020)
        price = max(0.02, price * (1 + drift))
        series.append(round(price, 2))
    series.reverse()
    return series


def _clear(conn) -> None:
    for table in (
        "collection_items",
        "custom_list_items",
        "custom_lists",
        "price_history",
        "value_history",
        "price_alerts",
        "ignored_groups",
        "ignored_missing",
    ):
        conn.execute(f"DELETE FROM {table}")


def load_demo_data(
    conn,
    *,
    seed: int = 20260726,
    days: int = 120,
    max_cards: int = 260,
    replace: bool = True,
) -> dict:
    """Crea una coleccion de ejemplo. Devuelve un resumen de lo generado."""
    random.seed(seed)

    rows = conn.execute(
        """SELECT scryfall_id, name, rarity, finishes, collector_number, set_code, raw_json
           FROM printings
           WHERE is_stub = 0 AND is_art_series = 0
             AND is_token = 0 AND is_emblem = 0
             AND lang = 'en'
           ORDER BY set_code, collector_number_sort, name"""
    ).fetchall()
    if len(rows) < 20:
        raise ValueError(
            "El catalogo esta vacio o es muy pequeno. Sincroniza el catalogo "
            "antes de cargar los datos de prueba."
        )

    today = date.today()
    if replace:
        _clear(conn)

    # Muestra estable: barajamos con la semilla y nos quedamos con una parte.
    pool = list(rows)
    random.shuffle(pool)
    chosen = pool[: min(max_cards, len(pool))]

    # Precio: el de Scryfall guardado en el JSON de la impresion, que es el
    # mismo que muestra la app. Si una carta no tiene precio publicado se queda
    # en N/D. Solo si el catalogo entero viene sin precios se inventan, para que
    # el ejemplo no salga vacio.
    def _real_price(row, finish):
        if not row["raw_json"]:
            return None
        try:
            prices = (json.loads(row["raw_json"]) or {}).get("prices") or {}
        except (ValueError, TypeError):
            return None
        value = price_for_finish(prices, finish)
        return float(value) if value is not None and value > 0 else None

    def _has_any_price(row):
        if not row["raw_json"]:
            return False
        try:
            prices = (json.loads(row["raw_json"]) or {}).get("prices") or {}
        except (ValueError, TypeError):
            return False
        return any(prices.get(k) for k in ("eur", "eur_foil", "eur_etched"))

    invent_all = not any(_has_any_price(r) for r in rows[:200])

    variants: list[tuple[int, int, float | None]] = []  # (variant_id, quantity, price)
    total_units = 0
    for row in chosen:
        try:
            finishes = json.loads(row["finishes"] or "[]") or ["nonfoil"]
        except (ValueError, TypeError):
            finishes = ["nonfoil"]
        finishes = [f for f in finishes if f in ("nonfoil", "foil", "etched")] or ["nonfoil"]

        # Un tercio de las cartas van en foil; el resto solo en normal.
        if "foil" in finishes and random.random() < 0.33:
            finish = "foil"
        else:
            finish = "nonfoil" if "nonfoil" in finishes else finishes[0]

        price = _real_price(row, finish)
        if price is not None:
            source = "scryfall:cardmarket"
        elif invent_all:
            price = _base_price(row["rarity"])
            if finish != "nonfoil":
                price = round(price * random.uniform(1.4, 2.6), 2)
            source = "demo"
        else:
            price = None
            source = None

        conn.execute(
            """INSERT INTO variants
                   (scryfall_id, finish, language, price_eur, price_currency,
                    price_source, price_synced_at, created_at)
               VALUES (?, ?, 'en', ?, 'EUR', ?, ?, ?)
               ON CONFLICT(scryfall_id, finish, language) DO UPDATE SET
                   price_eur = excluded.price_eur,
                   price_source = excluded.price_source,
                   price_synced_at = excluded.price_synced_at""",
            (row["scryfall_id"], finish, price, source, db.now_iso(), db.now_iso()),
        )
        variant_id = conn.execute(
            "SELECT id FROM variants WHERE scryfall_id = ? AND finish = ? AND language = 'en'",
            (row["scryfall_id"], finish),
        ).fetchone()["id"]

        quantity = random.choices([1, 2, 3, 4], weights=[62, 24, 10, 4])[0]
        added = today - timedelta(days=random.randint(0, days - 1))
        purchase = round(price * random.uniform(0.55, 1.15), 2) if price is not None else None

        conn.execute(
            """INSERT INTO collection_items
                   (variant_id, quantity, condition, purchase_price, purchase_currency,
                    price_at_add, added_at, source, counts_as_owned)
               VALUES (?, ?, 'near_mint', ?, 'EUR', ?, ?, 'demo', 1)""",
            (variant_id, quantity, purchase, purchase, added.isoformat()),
        )
        variants.append((variant_id, quantity, price))
        total_units += quantity

    # Historico: precios por variante + valor total del dia.
    value_by_day: dict[str, float] = {}
    for variant_id, quantity, price in variants:
        if price is None:
            continue  # sin precio publicado: N/D, no entra en el historico
        series = _walk_prices(price, days)
        for offset, day_price in enumerate(series):
            day = (today - timedelta(days=days - 1 - offset)).isoformat()
            conn.execute(
                "INSERT OR REPLACE INTO price_history(variant_id, day, price_eur) VALUES (?,?,?)",
                (variant_id, day, day_price),
            )
            value_by_day[day] = value_by_day.get(day, 0.0) + day_price * quantity

    for day, total in sorted(value_by_day.items()):
        conn.execute(
            """INSERT OR REPLACE INTO value_history
                   (day, total_eur, nd_units, priced_units, collection_units)
               VALUES (?, ?, 0, ?, ?)""",
            (day, round(total, 2), total_units, total_units),
        )

    # Listas de ejemplo.
    for name, description in DEMO_LISTS:
        conn.execute(
            "INSERT OR IGNORE INTO custom_lists(name, description, created_at, updated_at)"
            " VALUES (?,?,?,?)",
            (name, description, db.now_iso(), db.now_iso()),
        )
        list_id = conn.execute(
            "SELECT id FROM custom_lists WHERE name = ?", (name,)
        ).fetchone()["id"]
        picks = random.sample(variants, min(12, len(variants)))
        for variant_id, _quantity, _price in picks:
            conn.execute(
                """INSERT OR IGNORE INTO custom_list_items
                       (list_id, variant_id, quantity, created_at, updated_at)
                   VALUES (?, ?, 1, ?, ?)""",
                (list_id, variant_id, db.now_iso(), db.now_iso()),
            )

    # Un par de alertas de precio sobre las cartas mas caras.
    priced_variants = [v for v in variants if v[2] is not None]
    for variant_id, _quantity, price in sorted(priced_variants, key=lambda v: -v[2])[:3]:
        group = conn.execute(
            """SELECT p.set_code || '|' || p.collector_number || '|' || COALESCE(p.oracle_id, '') AS gk,
                      v.finish AS finish
               FROM variants v JOIN printings p ON p.scryfall_id = v.scryfall_id
               WHERE v.id = ?""",
            (variant_id,),
        ).fetchone()
        if not group:
            continue
        conn.execute(
            """INSERT OR IGNORE INTO price_alerts
                   (group_key, finish, max_price, active, created_at)
               VALUES (?, ?, ?, 1, ?)""",
            (group["gk"], group["finish"], round(price * 0.8, 2), db.now_iso()),
        )

    return {
        "cards": len(variants),
        "units": total_units,
        "days": len(value_by_day),
        "value_eur": round(value_by_day.get(today.isoformat(), 0.0), 2),
        "lists": len(DEMO_LISTS),
        "replaced": bool(replace),
    }
