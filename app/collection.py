# SPDX-License-Identifier: MIT
"""Consultas de coleccion, valor y faltantes.

El calculo de faltantes se hace SIEMPRE contra el catalogo y por VARIANTE
(impresion + acabado + idioma), nunca por nombre.
"""

from __future__ import annotations

from . import db

#: Fragmento SQL que define que impresiones pertenecen al catalogo FF.
#: - descarta las provisionales del CSV (is_stub)
#: - descarta art cards (van a revision aparte)
#: - acepta sets incluidos o cartas incluidas a mano
#: - respeta exclusiones explicitas
CATALOG_SCOPE_SQL = """
    p.is_stub = 0
    AND p.is_art_series = 0
    AND (
        (
            p.set_code IN (
                SELECT set_code FROM catalog_inclusion
                WHERE scope = 'set' AND status = 'included'
            )
            AND p.set_code NOT IN (
                SELECT set_code FROM catalog_inclusion
                WHERE scope = 'set' AND status = 'excluded'
            )
        )
        OR p.scryfall_id IN (
            SELECT scryfall_id FROM catalog_inclusion
            WHERE scope = 'card' AND status = 'included'
        )
    )
    AND p.scryfall_id NOT IN (
        SELECT scryfall_id FROM catalog_inclusion
        WHERE scope = 'card' AND status = 'excluded'
    )
"""

OWNED_CTE = """
    WITH owned AS (
        SELECT variant_id, SUM(quantity) AS qty
        FROM collection_items
        WHERE counts_as_owned = 1
        GROUP BY variant_id
    )
"""


def _filters(
    q: str | None = None,
    set_code: str | None = None,
    finish: str | None = None,
    language: str | None = None,
    rarity: str | None = None,
    kind: str | None = None,
) -> tuple[str, dict]:
    """Construye clausulas WHERE comunes. Devuelve (sql, params)."""
    clauses: list[str] = []
    params: dict = {}
    if q:
        clauses.append("(p.name LIKE :q OR p.printed_name LIKE :q)")
        params["q"] = f"%{q}%"
    if set_code:
        clauses.append("p.set_code = :set_code")
        params["set_code"] = set_code.lower()
    if finish:
        clauses.append("v.finish = :finish")
        params["finish"] = finish
    if language:
        clauses.append("v.language = :language")
        params["language"] = language
    if rarity:
        clauses.append("p.rarity = :rarity")
        params["rarity"] = rarity
    if kind == "token":
        clauses.append("p.is_token = 1")
    elif kind == "emblem":
        clauses.append("p.is_emblem = 1")
    elif kind == "card":
        clauses.append("p.is_token = 0 AND p.is_emblem = 0")
    return (" AND " + " AND ".join(clauses)) if clauses else "", params


# --------------------------------------------------------------------------
# Resumen
# --------------------------------------------------------------------------
def summary(conn, target_quantity: int = 1) -> dict:
    from . import groups as groups_mod

    GROUP_KEY_SQL = groups_mod.GROUP_KEY_SQL
    owned = conn.execute(
        """SELECT COUNT(*) AS items,
                  COALESCE(SUM(quantity), 0) AS units,
                  COUNT(DISTINCT variant_id) AS variants,
                  COALESCE(SUM(COALESCE(purchase_price, 0) * quantity), 0) AS purchase_total
           FROM collection_items WHERE counts_as_owned = 1"""
    ).fetchone()

    printings = conn.execute(
        """SELECT COUNT(DISTINCT v.scryfall_id) AS n
           FROM collection_items ci JOIN variants v ON v.id = ci.variant_id
           WHERE ci.counts_as_owned = 1"""
    ).fetchone()["n"]

    # Tarjetas = impresiones logicas distintas (mismo grupo que agrupa la app:
    # set + numero + oracle_id), no variantes de acabado/idioma.
    cards = conn.execute(
        f"""SELECT COUNT(DISTINCT {GROUP_KEY_SQL}) AS n
            FROM collection_items ci
            JOIN variants v ON v.id = ci.variant_id
            JOIN printings p ON p.scryfall_id = v.scryfall_id
            WHERE ci.counts_as_owned = 1"""
    ).fetchone()["n"]

    value = conn.execute(
        """SELECT COALESCE(SUM(v.price_eur * ci.quantity), 0) AS total,
                  COALESCE(SUM(CASE WHEN v.price_eur IS NULL THEN ci.quantity ELSE 0 END), 0) AS nd_units,
                  COUNT(DISTINCT CASE WHEN v.price_eur IS NOT NULL THEN v.id END) AS priced_variants
           FROM collection_items ci JOIN variants v ON v.id = ci.variant_id
           WHERE ci.counts_as_owned = 1"""
    ).fetchone()

    by_set = db.rows_to_dicts(
        conn.execute(
            f"""SELECT p.set_code, p.set_name, SUM(ci.quantity) AS units,
                       COUNT(DISTINCT v.id) AS variants,
                       COUNT(DISTINCT {GROUP_KEY_SQL}) AS cards,
                       ROUND(COALESCE(SUM(COALESCE(v.price_eur, 0) * ci.quantity), 0), 2) AS value
                FROM collection_items ci
                JOIN variants v ON v.id = ci.variant_id
                JOIN printings p ON p.scryfall_id = v.scryfall_id
                WHERE ci.counts_as_owned = 1
                GROUP BY p.set_code ORDER BY units DESC"""
        ).fetchall()
    )

    catalog_stats = conn.execute(
        f"""SELECT COUNT(*) AS printings,
                   COUNT(DISTINCT p.set_code) AS sets
            FROM printings p WHERE {CATALOG_SCOPE_SQL}"""
    ).fetchone()
    catalog_variants = conn.execute(
        f"""SELECT COUNT(*) AS n FROM variants v
            JOIN printings p ON p.scryfall_id = v.scryfall_id
            WHERE {CATALOG_SCOPE_SQL}"""
    ).fetchone()["n"]

    artcards = conn.execute(
        """SELECT
             SUM(CASE WHEN status='pending' THEN 1 ELSE 0 END) AS pending,
             SUM(CASE WHEN status='confirmed' THEN 1 ELSE 0 END) AS confirmed,
             SUM(CASE WHEN status='discarded' THEN 1 ELSE 0 END) AS discarded,
             COALESCE(SUM(CASE WHEN status='confirmed' THEN quantity ELSE 0 END), 0) AS confirmed_units,
             COALESCE(SUM(CASE WHEN owned=1 THEN 1 ELSE 0 END), 0) AS owned,
             COALESCE(SUM(CASE WHEN owned=0 AND id NOT IN (
                 SELECT CAST(substr(group_key, 5) AS INTEGER) FROM ignored_groups
                 WHERE group_key LIKE 'art:%'
             ) THEN 1 ELSE 0 END), 0) AS missing
           FROM artcard_review"""
    ).fetchone()

    # La fiabilidad del catalogo la decide coverage (sets sincronizados, errores,
    # candidatas sin curar e IDs del CSV sin resolver).
    from . import coverage as coverage_mod

    cov = coverage_mod.build_coverage(conn)

    # Faltantes por GRUPO + acabado (todas las traducciones cuentan juntas).
    # Una sola consulta ligera (COUNT) devuelve el total y el de ingles.
    missing_counts = groups_mod.count_missing_groups_by_language(conn, target_quantity)
    missing_all = missing_counts["total"]
    missing_en = missing_counts["en"]
    missing_by_finish = groups_mod.count_missing_groups_by_finish(conn, target_quantity)

    lists_count = conn.execute("SELECT COUNT(*) AS n FROM custom_lists").fetchone()["n"]
    lists_items = conn.execute(
        "SELECT COALESCE(SUM(quantity),0) AS n FROM custom_list_items"
    ).fetchone()["n"]

    last_catalog = db.get_meta(conn, "catalog_last_sync")
    last_prices = db.get_meta(conn, "prices_last_sync")

    from . import alerts as alerts_mod

    return {
        "collection": {
            "items": owned["items"],
            "units": owned["units"],
            "variants": owned["variants"],
            "cards": cards,
            "printings": printings,
            "purchase_total": round(owned["purchase_total"] or 0, 2),
        },
        "alerts": alerts_mod.alerts_summary(conn),
        "value": {
            "currency": "EUR",
            "total": round(value["total"] or 0, 2),
            "nd_units": value["nd_units"],
            "priced_variants": value["priced_variants"],
            "prices_last_sync": last_prices,
        },
        "by_set": by_set,
        "catalog": {
            "printings": catalog_stats["printings"],
            "variants": catalog_variants,
            "sets": catalog_stats["sets"],
            "included_sets": cov["included_sets"],
            "pending_sets": cov["pending_sets"],
            "generic_sets": cov["generic_sets"],
            "synced_sets": len(cov["synced_sets"]),
            "last_sync": last_catalog,
            "complete": cov["reliable"],
            "candidates_pending": cov["candidates_pending"],
            "unreliable_reasons": cov["unreliable_reasons"],
        },
        "missing": {
            "total": missing_all,
            "english": missing_en,
            "by_finish": missing_by_finish,
        },
        "lists": {"count": lists_count, "items": lists_items},
        "artcards": {
            "pending": artcards["pending"] or 0,
            "confirmed": artcards["confirmed"] or 0,
            "discarded": artcards["discarded"] or 0,
            "confirmed_units": artcards["confirmed_units"] or 0,
            "owned": artcards["owned"] or 0,
            "missing": artcards["missing"] or 0,
        },
    }


# --------------------------------------------------------------------------
# Galeria / lista de la coleccion
# --------------------------------------------------------------------------
def collection_page(
    conn,
    q: str | None = None,
    set_code: str | None = None,
    finish: str | None = None,
    language: str | None = None,
    rarity: str | None = None,
    kind: str | None = None,
    sort: str = "name",
    page: int = 1,
    per_page: int = 60,
) -> dict:
    where, params = _filters(q, set_code, finish, language, rarity, kind)
    order = {
        "name": "p.name COLLATE NOCASE, p.set_code, p.collector_number_sort",
        "value": "value_total DESC",
        "quantity": "quantity DESC",
        "recent": "added_at DESC",
        "set": "p.set_code, p.collector_number_sort",
    }.get(sort, "p.name COLLATE NOCASE")

    base = f"""
        FROM collection_items ci
        JOIN variants v ON v.id = ci.variant_id
        JOIN printings p ON p.scryfall_id = v.scryfall_id
        WHERE ci.counts_as_owned = 1 {where}
        GROUP BY v.id
    """
    total = conn.execute(f"SELECT COUNT(*) AS n FROM (SELECT v.id {base})", params).fetchone()["n"]

    page = max(1, int(page))
    per_page = min(200, max(1, int(per_page)))
    rows = conn.execute(
        f"""SELECT v.id AS variant_id, v.finish, v.language, v.price_eur,
                   v.price_synced_at, p.scryfall_id, p.name, p.set_code, p.set_name,
                   p.collector_number, p.rarity, p.type_line, p.layout,
                   p.image_small, p.image_normal, p.is_token, p.is_emblem,
                   p.is_art_series,
                   SUM(ci.quantity) AS quantity,
                   GROUP_CONCAT(DISTINCT ci.condition) AS conditions,
                   SUM(COALESCE(ci.purchase_price, 0) * ci.quantity) AS purchase_total,
                   SUM(COALESCE(v.price_eur, 0) * ci.quantity) AS value_total,
                   MIN(ci.added_at) AS added_at
            {base}
            ORDER BY {order}
            LIMIT :limit OFFSET :offset""",
        {**params, "limit": per_page, "offset": (page - 1) * per_page},
    ).fetchall()

    items = db.rows_to_dicts(rows)
    for item in items:
        item["price_nd"] = item["price_eur"] is None
        item["value_total"] = round(item["value_total"] or 0, 2)
        item["purchase_total"] = round(item["purchase_total"] or 0, 2)
    return {"total": total, "page": page, "per_page": per_page, "items": items}


# --------------------------------------------------------------------------
# Faltantes
# --------------------------------------------------------------------------
def missing_page(
    conn,
    target_quantity: int = 1,
    q: str | None = None,
    set_code: str | None = None,
    finish: str | None = None,
    language: str | None = None,
    rarity: str | None = None,
    kind: str | None = None,
    sort: str = "name",
    page: int = 1,
    per_page: int = 100,
    include_ignored: bool = False,
) -> dict:
    where, params = _filters(q, set_code, finish, language, rarity, kind)
    params["target"] = int(target_quantity)
    ignored_clause = "" if include_ignored else (
        " AND v.id NOT IN (SELECT variant_id FROM ignored_missing)"
    )
    order = {
        "name": "p.name COLLATE NOCASE, p.set_code, p.collector_number_sort",
        "set": "p.set_code, p.collector_number_sort",
        "price": "v.price_eur DESC NULLS LAST",
        "language": "v.language, p.name COLLATE NOCASE",
    }.get(sort, "p.name COLLATE NOCASE")

    base = f"""
        {OWNED_CTE}
        SELECT v.id AS variant_id, v.finish, v.language, v.price_eur,
               p.scryfall_id, p.name, p.set_code, p.set_name, p.collector_number,
               p.rarity, p.type_line, p.image_small, p.image_normal,
               p.is_token, p.is_emblem, p.is_art_series, p.lang AS printing_lang,
               COALESCE(o.qty, 0) AS owned,
               EXISTS(SELECT 1 FROM ignored_missing ig WHERE ig.variant_id = v.id) AS ignored
        FROM variants v
        JOIN printings p ON p.scryfall_id = v.scryfall_id
        LEFT JOIN owned o ON o.variant_id = v.id
        WHERE {CATALOG_SCOPE_SQL}
          AND COALESCE(o.qty, 0) < :target
          {ignored_clause}
          {where}
    """
    total = conn.execute(f"SELECT COUNT(*) AS n FROM ({base})", params).fetchone()["n"]

    page = max(1, int(page))
    per_page = min(300, max(1, int(per_page)))
    rows = conn.execute(
        f"{base} ORDER BY {order} LIMIT :limit OFFSET :offset",
        {**params, "limit": per_page, "offset": (page - 1) * per_page},
    ).fetchall()
    items = db.rows_to_dicts(rows)
    for item in items:
        item["price_nd"] = item["price_eur"] is None
    return {"total": total, "page": page, "per_page": per_page, "items": items}


def count_missing(
    conn,
    target_quantity: int = 1,
    language: str | None = None,
    set_code: str | None = None,
    finish: str | None = None,
    include_ignored: bool = False,
) -> int:
    where, params = _filters(set_code=set_code, finish=finish, language=language)
    params["target"] = int(target_quantity)
    ignored_clause = "" if include_ignored else (
        " AND v.id NOT IN (SELECT variant_id FROM ignored_missing)"
    )
    row = conn.execute(
        f"""{OWNED_CTE}
            SELECT COUNT(*) AS n FROM variants v
            JOIN printings p ON p.scryfall_id = v.scryfall_id
            LEFT JOIN owned o ON o.variant_id = v.id
            WHERE {CATALOG_SCOPE_SQL}
              AND COALESCE(o.qty, 0) < :target {ignored_clause} {where}""",
        params,
    ).fetchone()
    return int(row["n"])


# --------------------------------------------------------------------------
# Comparacion de precios entre idiomas
# --------------------------------------------------------------------------
def price_comparison(conn, scryfall_id: str) -> dict:
    """Mismo set + numero de coleccionista en todos los idiomas/acabados."""
    row = conn.execute(
        "SELECT set_code, collector_number, name FROM printings WHERE scryfall_id = ?",
        (scryfall_id,),
    ).fetchone()
    if not row:
        return {"found": False, "rows": []}
    rows = conn.execute(
        """SELECT v.id AS variant_id, v.finish, v.language, v.price_eur,
                  v.price_synced_at, p.scryfall_id, p.name, p.set_code,
                  p.collector_number, p.lang AS printing_lang, p.printed_name
           FROM variants v
           JOIN printings p ON p.scryfall_id = v.scryfall_id
           WHERE p.set_code = ? AND p.collector_number = ?
           ORDER BY v.language, v.finish""",
        (row["set_code"], row["collector_number"]),
    ).fetchall()
    items = db.rows_to_dicts(rows)
    for item in items:
        item["price_nd"] = item["price_eur"] is None
    return {
        "found": True,
        "name": row["name"],
        "set_code": row["set_code"],
        "collector_number": row["collector_number"],
        "rows": items,
    }


# --------------------------------------------------------------------------
# Datos auxiliares para filtros
# --------------------------------------------------------------------------
def card_detail(conn, scryfall_id: str) -> dict | None:
    """Ficha completa de una impresion para el visor de detalle.

    Incluye las dos caras (si las hay) leyendo `raw_json`, las variantes con su
    precio y, si esta en la coleccion, cantidad, condiciones y coste.
    """
    import json

    row = conn.execute(
        "SELECT * FROM printings WHERE scryfall_id = ?", (scryfall_id,)
    ).fetchone()
    if not row:
        return None
    printing = dict(row)

    try:
        raw = json.loads(printing.get("raw_json") or "{}")
    except (TypeError, ValueError):
        raw = {}

    faces: list[dict] = []
    for index, face in enumerate(raw.get("card_faces") or []):
        uris = face.get("image_uris") or {}
        faces.append(
            {
                "index": index,
                "name": face.get("name"),
                "type_line": face.get("type_line"),
                "oracle_text": face.get("oracle_text"),
                "mana_cost": face.get("mana_cost"),
                "image_normal": uris.get("normal"),
                "image_large": uris.get("large"),
                "image_png": uris.get("png"),
            }
        )
    if not faces:
        faces = [
            {
                "index": 0,
                "name": printing["name"],
                "type_line": printing["type_line"],
                "oracle_text": printing["oracle_text"],
                "mana_cost": printing["mana_cost"],
                "image_normal": printing["image_normal"],
                "image_large": printing["image_large"],
                "image_png": printing["image_png"],
            }
        ]

    variants = db.rows_to_dicts(
        conn.execute(
            """SELECT v.id AS variant_id, v.finish, v.language, v.price_eur,
                      v.price_synced_at,
                      COALESCE(SUM(CASE WHEN ci.counts_as_owned = 1
                                        THEN ci.quantity ELSE 0 END), 0) AS owned,
                      GROUP_CONCAT(DISTINCT CASE WHEN ci.counts_as_owned = 1
                                                 THEN ci.condition END) AS conditions,
                      COALESCE(SUM(CASE WHEN ci.counts_as_owned = 1
                                        THEN COALESCE(ci.purchase_price, 0) * ci.quantity
                                        ELSE 0 END), 0) AS purchase_total
               FROM variants v
               LEFT JOIN collection_items ci ON ci.variant_id = v.id
               WHERE v.scryfall_id = ?
               GROUP BY v.id
               ORDER BY v.language, v.finish""",
            (scryfall_id,),
        ).fetchall()
    )
    for variant in variants:
        variant["price_nd"] = variant["price_eur"] is None
        variant["purchase_total"] = round(variant["purchase_total"] or 0, 2)

    owned_units = sum(v["owned"] for v in variants)
    value = sum((v["price_eur"] or 0) * v["owned"] for v in variants)

    try:
        finishes = json.loads(printing.get("finishes") or "[]")
    except (TypeError, ValueError):
        finishes = []

    return {
        "scryfall_id": printing["scryfall_id"],
        "name": printing["name"],
        "printed_name": printing.get("printed_name"),
        "set_code": printing["set_code"],
        "set_name": printing.get("set_name"),
        "collector_number": printing.get("collector_number"),
        "rarity": printing.get("rarity"),
        "lang": printing.get("lang"),
        "type_line": printing.get("type_line"),
        "oracle_text": printing.get("oracle_text"),
        "mana_cost": printing.get("mana_cost"),
        "layout": printing.get("layout"),
        "finishes": finishes,
        "released_at": printing.get("released_at"),
        "scryfall_uri": printing.get("scryfall_uri"),
        "is_token": bool(printing.get("is_token")),
        "is_emblem": bool(printing.get("is_emblem")),
        "is_art_series": bool(printing.get("is_art_series")),
        "is_stub": bool(printing.get("is_stub")),
        "inclusion_source": printing.get("inclusion_source"),
        "faces": faces,
        "variants": variants,
        "owned_units": owned_units,
        "in_collection": owned_units > 0,
        "value_eur": round(value, 2),
        "price_nd": all(v["price_eur"] is None for v in variants) if variants else True,
    }


def is_ff_printing(conn, scryfall_id: str) -> bool:
    """True si la impresión está dentro del alcance FF del catálogo.

    No basta con que el ID exista en `printings`: tiene que ser una carta
    Final Fantasy admitida (set incluido, regla curada, promo_types ff o
    inclusión manual). Excluye art cards.
    """
    if not scryfall_id:
        return False
    row = conn.execute(
        f"SELECT 1 FROM printings p WHERE p.scryfall_id = ? AND {CATALOG_SCOPE_SQL}",
        (scryfall_id,),
    ).fetchone()
    return row is not None


#: Tipos de carta con etiqueta en espanol. Solo se ofrecen los que existen.
_TYPE_DEFS = (
    ("Creature", "Criatura"),
    ("Instant", "Instantáneo"),
    ("Sorcery", "Conjuro"),
    ("Enchantment", "Encantamiento"),
    ("Artifact", "Artefacto"),
    ("Land", "Tierra"),
    ("Planeswalker", "Planeswalker"),
    ("Battle", "Batalla"),
)


def _present_types(conn) -> list[dict]:
    """Tipos de carta que de verdad existen en el catalogo (evita filtros vacios)."""
    out = []
    for value, label in _TYPE_DEFS:
        row = conn.execute(
            "SELECT 1 FROM printings WHERE is_stub = 0 AND type_line LIKE ? LIMIT 1",
            (f"%{value}%",),
        ).fetchone()
        if row:
            out.append({"value": value, "label": label})
    return out


def filter_options(conn) -> dict:
    sets = db.rows_to_dicts(
        conn.execute(
            """SELECT p.set_code, COALESCE(s.name, MAX(p.set_name)) AS name,
                      COUNT(DISTINCT v.id) AS variants
               FROM variants v
               JOIN printings p ON p.scryfall_id = v.scryfall_id
               LEFT JOIN sets s ON s.code = p.set_code
               WHERE p.is_stub = 0
               GROUP BY p.set_code ORDER BY p.set_code"""
        ).fetchall()
    )
    languages = [
        r["language"]
        for r in conn.execute(
            "SELECT DISTINCT language FROM variants ORDER BY language"
        ).fetchall()
    ]
    owned_languages = [
        r["language"]
        for r in conn.execute(
            """SELECT DISTINCT v.language FROM variants v
               JOIN collection_items ci ON ci.variant_id = v.id
               WHERE ci.counts_as_owned = 1
               ORDER BY v.language"""
        ).fetchall()
    ]
    rarities = [
        r["rarity"]
        for r in conn.execute(
            "SELECT DISTINCT rarity FROM printings WHERE rarity IS NOT NULL ORDER BY rarity"
        ).fetchall()
    ]
    cmc_range = conn.execute(
        "SELECT COALESCE(MIN(cmc), 0) AS min_cmc, COALESCE(MAX(cmc), 20) AS max_cmc FROM printings"
    ).fetchone()
    return {
        "sets": sets,
        "languages": languages,
        "owned_languages": owned_languages,
        "rarities": rarities,
        "finishes": ["nonfoil", "foil", "etched"],
        "colors": [
            {"value": "W", "label": "Blanco"},
            {"value": "U", "label": "Azul"},
            {"value": "B", "label": "Negro"},
            {"value": "R", "label": "Rojo"},
            {"value": "G", "label": "Verde"},
            {"value": "multicolor", "label": "Multicolor"},
            {"value": "colorless", "label": "Incoloro"},
        ],
        "types": _present_types(conn),
        "cmc": {
            "min": int(float(cmc_range["min_cmc"] or 0)),
            "max": int(float(cmc_range["max_cmc"] or 20)) + (0 if float(cmc_range["max_cmc"] or 0).is_integer() else 1),
        },
    }
