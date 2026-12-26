# SPDX-License-Identifier: MIT
"""Agrupacion por IMPRESION LOGICA (una tarjeta por grupo, acabados dentro).

Clave de grupo: `set_code | collector_number | oracle_id` (con fallback a
set+numero cuando no hay oracle_id).

Reglas del rediseno:
  * Coleccion y faltantes muestran UNA entrada por grupo, no por acabado.
  * Cada entrada lleva `finishes`: {nonfoil: {owned, price}, foil: {...}} con
    solo los acabados que existen de verdad en el catalogo de esa impresion.
  * Faltantes: el grupo aparece si ALGUN acabado esta por debajo del objetivo.
  * Ignoradas: una entrada por grupo con los acabados ignorados marcados.
  * La imagen y el scryfall_id prefieren la impresion en ingles.
  * Revalorizacion por grupo: baseline (price_at_add/purchase_price) vs actual.
"""

from __future__ import annotations

import hashlib

from . import activity, db

#: Fragmento SQL de la clave de grupo (requiere alias `p` para printings).
GROUP_KEY_SQL = "p.set_code || '|' || p.collector_number || '|' || COALESCE(p.oracle_id, '')"

#: Orden de idiomas: ingles primero, luego alfabetico.
LANG_ORDER_SQL = "CASE v.language WHEN 'en' THEN 0 ELSE 1 END, v.language"

#: Acabados que la UI muestra (etched existe en BD pero no se ofrece).
UI_FINISHES = ("nonfoil", "foil")

#: Categorias de arte (artcard_review). Se piden con `kind=art` / `kind=art_gold`.
ART_KINDS = ("art", "art_gold")


def group_key(conn, variant_id: int) -> str | None:
    row = conn.execute(
        f"""SELECT {GROUP_KEY_SQL} AS gk
            FROM variants v JOIN printings p ON p.scryfall_id = v.scryfall_id
            WHERE v.id = ?""",
        (variant_id,),
    ).fetchone()
    return row["gk"] if row else None


def variant_finish(conn, variant_id: int) -> str | None:
    row = conn.execute("SELECT finish FROM variants WHERE id=?", (variant_id,)).fetchone()
    return row["finish"] if row else None


def group_variants(conn, group_key_value: str) -> list[dict]:
    """Todas las variantes (idioma x acabado) del grupo, con lo que tienes."""
    rows = conn.execute(
        f"""SELECT v.id AS variant_id, v.finish, v.language, v.price_eur,
                   v.price_synced_at,
                   COALESCE(SUM(CASE WHEN ci.counts_as_owned = 1
                                     THEN ci.quantity ELSE 0 END), 0) AS owned,
                   p.scryfall_id, p.name, p.set_code, p.set_name,
                   p.collector_number, p.rarity, p.image_small, p.image_normal,
                   p.printed_name
            FROM variants v
            JOIN printings p ON p.scryfall_id = v.scryfall_id
            LEFT JOIN collection_items ci ON ci.variant_id = v.id
            WHERE {GROUP_KEY_SQL} = :gk
            GROUP BY v.id
            ORDER BY v.finish, {LANG_ORDER_SQL}""",
        {"gk": group_key_value},
    ).fetchall()
    return db.rows_to_dicts(rows)


def _finish_data(conn, group_key_value: str) -> dict[str, dict]:
    """{finish: {owned, price, ignored}} solo para acabados del catalogo."""
    rows = conn.execute(
        f"""SELECT v.finish AS finish,
                   COALESCE(SUM(CASE WHEN ci.counts_as_owned = 1
                                     THEN ci.quantity ELSE 0 END), 0) AS owned,
                   MIN(v.price_eur) AS price,
                   EXISTS(SELECT 1 FROM ignored_groups ig
                          WHERE ig.group_key = ? AND ig.finish = v.finish) AS ignored
            FROM variants v
            JOIN printings p ON p.scryfall_id = v.scryfall_id
            LEFT JOIN collection_items ci ON ci.variant_id = v.id
            WHERE {GROUP_KEY_SQL} = ?
            GROUP BY v.finish""",
        (group_key_value, group_key_value),
    ).fetchall()
    return {
        row["finish"]: {
            "owned": row["owned"],
            "price": row["price"],
            "ignored": bool(row["ignored"]),
        }
        for row in rows
    }


def _finish_data_bulk(conn, keys: list[str]) -> dict[str, dict[str, dict]]:
    """Version BULK de `_finish_data`: UNA sola consulta para N grupos.

    Devuelve `{group_key: {finish: {owned, price, ignored}}}` con exactamente la
    misma forma y valores que `_finish_data` por grupo (solo acabados presentes en
    el catalogo de esa impresion).
    """
    unique = list(dict.fromkeys(k for k in keys if k))
    if not unique:
        return {}
    placeholders = ",".join("?" * len(unique))
    rows = conn.execute(
        f"""SELECT {GROUP_KEY_SQL} AS gk,
                   v.finish AS finish,
                   COALESCE(SUM(CASE WHEN ci.counts_as_owned = 1
                                     THEN ci.quantity ELSE 0 END), 0) AS owned,
                   MIN(v.price_eur) AS price,
                   MAX(CASE WHEN ig.id IS NULL THEN 0 ELSE 1 END) AS ignored
            FROM variants v
            JOIN printings p ON p.scryfall_id = v.scryfall_id
            LEFT JOIN collection_items ci ON ci.variant_id = v.id
            LEFT JOIN ignored_groups ig
                   ON ig.group_key = {GROUP_KEY_SQL} AND ig.finish = v.finish
            WHERE ({GROUP_KEY_SQL}) IN ({placeholders})
            GROUP BY gk, v.finish""",
        unique,
    ).fetchall()
    out: dict[str, dict[str, dict]] = {}
    for row in rows:
        out.setdefault(row["gk"], {})[row["finish"]] = {
            "owned": row["owned"],
            "price": row["price"],
            "ignored": bool(row["ignored"]),
        }
    return out


def _group_media(conn, keys: list[str]) -> dict[str, tuple[str | None, str | None]]:
    """{group_key: (image_normal, scryfall_id)} prefiriendo la impresion en ingles.

    Se consulta TODO el catalogo del grupo (no solo lo que tienes), para que la
    miniatura y la ficha salgan en ingles aunque solo poseas la version japonesa.
    """
    if not keys:
        return {}
    placeholders = ",".join("?" * len(keys))
    rows = conn.execute(
        f"""SELECT {GROUP_KEY_SQL} AS gk, v.language AS language,
                   p.image_normal AS image_normal, p.scryfall_id AS scryfall_id
            FROM variants v
            JOIN printings p ON p.scryfall_id = v.scryfall_id
            WHERE {GROUP_KEY_SQL} IN ({placeholders})
            ORDER BY CASE v.language WHEN 'en' THEN 0 ELSE 1 END, v.language""",
        keys,
    ).fetchall()
    media: dict[str, tuple[str | None, str | None]] = {}
    for row in rows:
        image, scryfall = media.get(row["gk"], (None, None))
        media[row["gk"]] = (
            image or row["image_normal"],
            scryfall or row["scryfall_id"],
        )
    return media


def _finishes_payload(finishes: dict[str, dict], target: int = 1) -> list[dict]:
    out = []
    for finish in UI_FINISHES:
        if finish not in finishes:
            continue
        data = finishes[finish]
        ignored = bool(data.get("ignored"))
        out.append(
            {
                "finish": finish,
                "owned": data["owned"],
                "price": data["price"],
                "ignored": ignored,
                "missing": data["owned"] < target and not ignored,
            }
        )
    return out


def _delta(baseline: float, current: float) -> tuple[float | None, float | None]:
    if not baseline or baseline <= 0:
        return None, None
    absolute = current - baseline
    return round(absolute, 2), round(absolute / baseline * 100, 1)


def _group_value(conn, group_key_value: str) -> dict:
    """Valor actual y revalorizacion de lo que tienes de este grupo."""
    row = conn.execute(
        f"""SELECT SUM(COALESCE(v.price_eur, 0) * ci.quantity) AS current,
                   SUM(COALESCE(ci.price_at_add, ci.purchase_price, 0) * ci.quantity) AS baseline
            FROM collection_items ci
            JOIN variants v ON v.id = ci.variant_id
            JOIN printings p ON p.scryfall_id = v.scryfall_id
            WHERE ci.counts_as_owned = 1 AND {GROUP_KEY_SQL} = ?""",
        (group_key_value,),
    ).fetchone()
    current = row["current"] or 0
    baseline = row["baseline"] or 0
    delta_abs, delta_pct = _delta(baseline, current)
    return {
        "value_total": round(current, 2),
        "baseline_total": round(baseline, 2),
        "delta_abs": delta_abs,
        "delta_pct": delta_pct,
    }


def group_detail(conn, group_key_value: str) -> dict | None:
    variants = group_variants(conn, group_key_value)
    if not variants:
        return None
    first = variants[0]
    finishes = []
    for finish, items in _finish_map(variants).items():
        finish_prices = [i["price_eur"] for i in items if i["price_eur"] is not None]
        finishes.append(
            {
                "finish": finish,
                "languages": [
                    {
                        "language": item["language"],
                        "variant_id": item["variant_id"],
                        "owned": item["owned"],
                        "price_eur": item["price_eur"],
                    }
                    for item in items
                ],
                "owned": sum(item["owned"] for item in items),
                "price": min(finish_prices) if finish_prices else None,
                "ignored": is_ignored(conn, group_key_value, finish),
            }
        )
    from . import alerts as alerts_mod

    owned_variants = [v for v in variants if v["owned"] > 0]
    pick = (
        next((v for v in owned_variants if v["finish"] == "nonfoil"), None)
        or (owned_variants[0] if owned_variants else None)
        or variants[0]
    )
    value = _group_value(conn, group_key_value)

    return {
        "group_key": group_key_value,
        "name": first["name"],
        "printed_name": first.get("printed_name"),
        "set_code": first["set_code"],
        "set_name": first.get("set_name"),
        "collector_number": first["collector_number"],
        "rarity": first["rarity"],
        "image_small": first.get("image_small"),
        "image_normal": first.get("image_normal"),
        "scryfall_id": first["scryfall_id"],
        "variants": variants,
        "finishes": finishes,
        "alerts": alerts_mod.alerts_for_group(conn, group_key_value),
        "owned_units": sum(v["owned"] for v in variants),
        "price_eur": pick["price_eur"],
        **value,
    }


def _finish_map(variants: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for variant in variants:
        out.setdefault(variant["finish"], []).append(variant)
    return out


# --------------------------------------------------------------------------
# Filtros comunes
# --------------------------------------------------------------------------
def _filters(
    q,
    set_code,
    finish,
    language,
    rarity,
    kind,
    *,
    finish_sql: str | None = None,
    color: str | None = None,
    card_type: str | None = None,
    cmc_min=None,
    cmc_max=None,
):
    clauses, params = [], {}
    if q:
        clauses.append("(name LIKE :q OR printed_name LIKE :q)")
        params["q"] = f"%{q}%"
    if set_code:
        clauses.append("set_code = :set_code")
        params["set_code"] = set_code.lower()
    if finish and finish_sql:
        clauses.append(finish_sql)
        params["finish"] = finish
    if rarity:
        clauses.append("rarity = :rarity")
        params["rarity"] = rarity
    if kind == "token":
        clauses.append("is_token = 1")
    elif kind == "emblem":
        clauses.append("is_emblem = 1")
    elif kind == "card":
        clauses.append("is_token = 0 AND is_emblem = 0")
    if language:
        clauses.append("(',' || languages || ',') LIKE :lang_like")
        params["lang_like"] = f"%,{language},%"
    if color:
        # color_identity es JSON: ["U", "W"], ["B"] o [] (incoloro).
        color = color.strip()
        if color == "multicolor":
            clauses.append(
                "(json_valid(color_identity) AND json_array_length(color_identity) > 1)"
            )
        elif color == "colorless":
            clauses.append(
                "(color_identity IS NULL OR color_identity IN ('', '[]')"
                " OR (json_valid(color_identity)"
                " AND json_array_length(color_identity) = 0))"
            )
        else:
            clauses.append(
                "(json_valid(color_identity) AND EXISTS ("
                "SELECT 1 FROM json_each(color_identity) WHERE json_each.value = :color))"
            )
            params["color"] = color.upper()
    if card_type:
        clauses.append("upper(COALESCE(type_line, '')) LIKE :type_like")
        params["type_like"] = f"%{card_type.strip().upper()}%"
    if cmc_min not in (None, ""):
        clauses.append("COALESCE(cmc, 0) >= :cmc_min")
        params["cmc_min"] = float(cmc_min)
    if cmc_max not in (None, ""):
        clauses.append("COALESCE(cmc, 0) <= :cmc_max")
        params["cmc_max"] = float(cmc_max)
    return (" AND " + " AND ".join(clauses)) if clauses else "", params


# --------------------------------------------------------------------------
# Artes como categoria (artcard_review): misma forma de fila que una carta
# --------------------------------------------------------------------------
def _art_sort_key(value) -> int:
    try:
        return int(str(value or "").strip() or 0)
    except ValueError:
        return 0


def _has(value) -> bool:
    return value not in (None, "", False)


def _art_blocked(finish=None, language=None, rarity=None, color=None,
                 card_type=None, cmc_min=None, cmc_max=None,
                 repeated=False) -> bool:
    """Filtros que solo existen en cartas.

    Las artes no tienen acabado, idioma, rareza, color, tipo ni coste: si el
    usuario filtra por cualquiera de ellos, no se mezclan en "Todo" (si no,
    saldrian artes que no cumplen el filtro).
    """
    return any(
        (
            _has(finish), _has(language), _has(rarity), _has(color),
            _has(card_type), _has(cmc_min), _has(cmc_max), bool(repeated),
        )
    )


def _lang_key(row) -> str:
    langs = row.get("languages")
    if isinstance(langs, str):
        return langs
    return ",".join(langs or [])


def _sort_key(sort: str):
    """Clave de orden comun para cartas y artes (lista mezclada)."""
    if sort == "value":
        return lambda r: (-(r.get("value_total") or 0), str(r.get("name") or "").lower())
    if sort == "quantity":
        return lambda r: (-(r.get("quantity") or 0), str(r.get("name") or "").lower())
    if sort == "price":
        return lambda r: (
            r.get("price_eur") is None,
            -(r.get("price_eur") or 0),
            str(r.get("name") or "").lower(),
        )
    if sort == "language":
        return lambda r: (_lang_key(r), str(r.get("name") or "").lower())
    if sort == "set":
        return lambda r: (
            str(r.get("set_code") or ""),
            _art_sort_key(r.get("collector_number")),
            str(r.get("name") or "").lower(),
        )
    return lambda r: (
        str(r.get("name") or "").lower(),
        str(r.get("set_code") or ""),
        _art_sort_key(r.get("collector_number")),
    )


def _merge_rows(rows: list[dict], art_items: list[dict], sort: str) -> list[dict]:
    """Mezcla cartas y artes en una sola lista ordenada."""
    if sort == "recent":
        # Las artes no guardan fecha de alta: van al final.
        rows = sorted(rows, key=lambda r: str(r.get("added_at") or ""), reverse=True)
        return list(rows) + list(art_items)
    return sorted(list(rows) + list(art_items), key=_sort_key(sort))



def _art_page(
    conn,
    *,
    owned: bool,
    kind: str,
    q=None,
    set_code=None,
    sort: str = "name",
    page: int = 1,
    per_page: int = 60,
    missing: bool = False,
    only_ids: list[int] | None = None,
    include_ignored: bool = False,
) -> dict:
    """Pagina de artes (normal + dorada) con la misma forma que las cartas.

    En coleccion (owned=True) salen las artes marcadas como en coleccion; en
    faltantes (owned=False) las que no (y que no esten descartadas).
    `kind='art_gold'` deja solo las doradas. `only_ids` sirve para listar artes
    concretas (por ejemplo las descartadas) sin mirar si estan en coleccion.
    No dependen de printings (que solo tiene la version sin firma): el precio se
    resuelve con el Scryfall ID del arte o de su normal en el catalogo auxiliar.
    """
    from . import artcards

    params: dict = {}
    clauses: list[str] = []
    if only_ids is not None:
        if not only_ids:
            return {"total": 0, "page": max(1, int(page)),
                    "per_page": per_page, "items": []}
        names = []
        for index, value in enumerate(only_ids):
            key = f"id{index}"
            names.append(f":{key}")
            params[key] = int(value)
        clauses.append(f"ar.id IN ({', '.join(names)})")
    else:
        clauses.append("ar.owned = :owned")
        params["owned"] = 1 if owned else 0
        if not owned and not include_ignored:
            # Las artes descartadas no vuelven a salir en faltantes.
            clauses.append(
                "NOT EXISTS (SELECT 1 FROM ignored_groups ig"
                " WHERE ig.group_key = 'art:' || ar.id)"
            )
    if kind == "art_gold":
        clauses.append("ar.variant = 'gold_stamped'")
    if q:
        clauses.append("ar.name LIKE :q")
        params["q"] = f"%{q}%"
    if set_code:
        clauses.append("ar.set_code = :set_code")
        params["set_code"] = str(set_code).strip().lower()
    where = " AND ".join(clauses)
    rows = conn.execute(
        f"""SELECT ar.id AS artcard_id, ar.name, ar.set_code, ar.collector_number,
                   ar.variant, ar.owned, ar.quantity, ar.scryfall_id,
                   (SELECT MIN(v.price_eur) FROM variants v
                     WHERE v.scryfall_id = {artcards.ART_PRICE_SID_SQL}) AS price_eur,
                   ac.image_crop_bottom AS image_crop_bottom,
                   ac.image_art_crop AS image_art_crop,
                   ac.image_normal AS image_normal
            FROM artcard_review ar
            LEFT JOIN artcard_catalog ac
                   ON ac.set_code = ar.set_code
                  AND ac.collector_number = ar.collector_number
                  AND ac.variant = ar.variant
            WHERE {where}""",
        params,
    ).fetchall()
    items: list[dict] = []
    for row in rows:
        price = row["price_eur"]
        set_code_value = (row["set_code"] or "").lower()
        variant = row["variant"]
        crop_bottom = bool(row["image_crop_bottom"])
        # Todas las artes se pintan en vertical (como las doradas). El arte de
        # la variante normal viene del art_crop de la carta base (sin firma):
        # apaisado casi siempre y vertical en las Sagas, asi que se recorta al
        # marco vertical. En las Sagas el recorte va anclado arriba para que la
        # linea de tipo del borde inferior quede fuera.
        landscape = False
        source_url = row["image_art_crop"] or row["image_normal"] or ""
        version = hashlib.sha1(source_url.encode("utf-8")).hexdigest()[:10] if source_url else ""
        items.append(
            {
                "kind": "art",
                "artcard_id": int(row["artcard_id"]),
                "group_key": f"art:{row['artcard_id']}",
                "name": row["name"],
                "printed_name": None,
                "set_code": set_code_value,
                "set_name": None,
                "collector_number": row["collector_number"],
                "rarity": None,
                "variant": variant,
                "owned": bool(row["owned"]),
                "quantity": int(row["quantity"] or 1) if owned else 1,
                "price_eur": round(float(price), 2) if price is not None else None,
                "value_total": round(float(price or 0) * (int(row["quantity"] or 1) if owned else 0), 2),
                "scryfall_id": row["scryfall_id"],
                "image_normal": None,
                "image_version": version,
                "image_landscape": landscape,
                "image_crop_bottom": crop_bottom,
                "languages": ["en"],
                "finishes": [],
                "missing_finishes": [variant] if missing else [],
                "artcard": True,
            }
        )
    if sort in ("price", "value"):
        items.sort(key=lambda i: (i["price_eur"] is None, -(i["price_eur"] or 0), (i["name"] or "").lower()))
    elif sort == "set":
        items.sort(key=lambda i: (i["set_code"], _art_sort_key(i["collector_number"]),
                                  str(i["collector_number"]), (i["name"] or "").lower()))
    else:
        items.sort(key=lambda i: ((i["name"] or "").lower(), i["set_code"],
                                  _art_sort_key(i["collector_number"])))
    total = len(items)
    page = max(1, int(page))
    per_page = min(300, max(1, int(per_page)))
    start = (page - 1) * per_page
    return {"total": total, "page": page, "per_page": per_page,
            "items": items[start:start + per_page]}


# --------------------------------------------------------------------------
# Coleccion agrupada (una fila por impresion)
def _enrich_collection_rows(conn, rows: list[dict]) -> None:
    """Completa las filas de coleccion (valor, revalorizacion, acabados, imagen)."""
    for row in rows:
        row["value_total"] = round(row["value_total"] or 0, 2)
        baseline = row["baseline_total"] or 0
        delta_abs, delta_pct = _delta(baseline, row["value_total"])
        row["baseline_total"] = round(baseline, 2)
        row["delta_abs"] = delta_abs
        row["delta_pct"] = delta_pct
        row["languages"] = sorted(set((row["languages"] or "").split(",")) - {""})
    if not rows:
        return
    keys = [row["group_key"] for row in rows]
    finishes = _finish_data_bulk(conn, keys)
    media = _group_media(conn, keys)
    for row in rows:
        row["finishes"] = _finishes_payload(finishes.get(row["group_key"], {}))
        image, scryfall = media.get(row["group_key"], (None, None))
        row["image_normal"] = image or row["image_en"] or row["image_any"]
        row["scryfall_id"] = scryfall or row["scryfall_en"] or row["scryfall_any"]


# --------------------------------------------------------------------------
def collection_groups(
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
    repeated: bool = False,
    color: str | None = None,
    card_type: str | None = None,
    cmc_min=None,
    cmc_max=None,
    include_art: bool = False,
) -> dict:
    if kind in ART_KINDS:
        return _art_page(conn, owned=True, kind=kind, q=q, set_code=set_code,
                         sort=sort, page=page, per_page=per_page)
    # "Todo" (sin categoria) incluye las artes, salvo que haya un filtro que
    # solo tenga sentido para cartas. La API lo pide con include_art=True.
    include_art = include_art and not kind and not _art_blocked(
        finish=finish, language=language, rarity=rarity, color=color,
        card_type=card_type, cmc_min=cmc_min, cmc_max=cmc_max, repeated=repeated,
    )
    finish_sql = (
        "EXISTS (SELECT 1 FROM collection_items ci2 "
        "JOIN variants v2 ON v2.id = ci2.variant_id "
        "JOIN printings p2 ON p2.scryfall_id = v2.scryfall_id "
        f"WHERE {GROUP_KEY_SQL.replace('p.', 'p2.')} = owned.group_key "
        "AND v2.finish = :finish AND ci2.counts_as_owned = 1)"
    )
    where, params = _filters(
        q,
        set_code,
        finish,
        language,
        rarity,
        kind,
        finish_sql=finish_sql,
        color=color,
        card_type=card_type,
        cmc_min=cmc_min,
        cmc_max=cmc_max,
    )
    if repeated:
        where += " AND quantity > 1"
    order = {
        "name": "name COLLATE NOCASE, set_code, collector_number_sort, collector_number",
        "value": "value_total DESC",
        "quantity": "quantity DESC",
        "set": "set_code, collector_number_sort, collector_number",
        "recent": "added_at DESC",
    }.get(sort, "name COLLATE NOCASE")

    base = f"""
        WITH owned AS (
            SELECT {GROUP_KEY_SQL} AS group_key,
                   SUM(ci.quantity) AS quantity,
                   SUM(COALESCE(v.price_eur, 0) * ci.quantity) AS value_total,
                   SUM(COALESCE(ci.price_at_add, ci.purchase_price, 0) * ci.quantity)
                       AS baseline_total,
                   MIN(ci.added_at) AS added_at,
                   MIN(p.name) AS name, MIN(p.printed_name) AS printed_name,
                   MIN(p.set_code) AS set_code, MIN(p.set_name) AS set_name,
                   MIN(p.collector_number) AS collector_number,
                   MIN(p.collector_number_sort) AS collector_number_sort,
                   MIN(p.rarity) AS rarity,
                   MIN(p.color_identity) AS color_identity,
                   MIN(p.type_line) AS type_line,
                   MIN(p.cmc) AS cmc,
                   MIN(CASE WHEN v.language = 'en' THEN p.image_normal END) AS image_en,
                   MIN(p.image_normal) AS image_any,
                   MIN(CASE WHEN v.language = 'en' THEN p.scryfall_id END) AS scryfall_en,
                   MIN(p.scryfall_id) AS scryfall_any,
                   MAX(p.is_token) AS is_token, MAX(p.is_emblem) AS is_emblem,
                   GROUP_CONCAT(DISTINCT v.language) AS languages
            FROM collection_items ci
            JOIN variants v ON v.id = ci.variant_id
            JOIN printings p ON p.scryfall_id = v.scryfall_id
            WHERE ci.counts_as_owned = 1
            GROUP BY group_key
        )
        SELECT * FROM owned WHERE 1=1 {where}
    """
    total = conn.execute(f"SELECT COUNT(*) AS n FROM ({base})", params).fetchone()["n"]

    page = max(1, int(page))
    per_page = min(200, max(1, int(per_page)))
    if include_art:
        # "Todo" incluye las artes: se mezclan con las cartas y se pagina la
        # lista ya unida (si no, la pagina 1 saldria sin artes y la ultima solo
        # con artes).
        rows = db.rows_to_dicts(conn.execute(f"{base} ORDER BY {order}", params).fetchall())
        art_items = _art_page(
            conn, owned=True, kind="art", q=q, set_code=set_code,
            sort=sort, page=1, per_page=100000,
        )["items"]
        merged = _merge_rows(rows, art_items, sort)
        start = (page - 1) * per_page
        items = merged[start:start + per_page]
        _enrich_collection_rows(conn, [row for row in items if not row.get("artcard")])
        return {"total": len(merged), "page": page, "per_page": per_page, "items": items}

    rows = db.rows_to_dicts(
        conn.execute(
            f"{base} ORDER BY {order} LIMIT :limit OFFSET :offset",
            {**params, "limit": per_page, "offset": (page - 1) * per_page},
        ).fetchall()
    )
    _enrich_collection_rows(conn, rows)
    return {"total": total, "page": page, "per_page": per_page, "items": rows}


# --------------------------------------------------------------------------
# Faltantes agrupados (una fila por impresion con algun acabado pendiente)
# --------------------------------------------------------------------------
def _enrich_missing_rows(conn, rows: list[dict], target_quantity) -> None:
    """Completa las filas de faltantes (acabados que faltan, imagen)."""
    if not rows:
        return
    data_bulk = _finish_data_bulk(conn, [row["group_key"] for row in rows])
    for row in rows:
        row["image_normal"] = row["image_en"] or row["image_any"]
        row["scryfall_id"] = row["scryfall_en"] or row["scryfall_any"]
        row["languages"] = sorted(set((row["languages"] or "").split(",")) - {""})
        row["finishes"] = _finishes_payload(
            data_bulk.get(row["group_key"], {}), target=int(target_quantity)
        )
        row["missing_finishes"] = [f["finish"] for f in row["finishes"] if f["missing"]]


def missing_groups(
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
    color: str | None = None,
    card_type: str | None = None,
    cmc_min=None,
    cmc_max=None,
    include_art: bool = False,
) -> dict:
    if kind in ART_KINDS:
        return _art_page(conn, owned=False, kind=kind, q=q, set_code=set_code,
                         sort=sort, page=page, per_page=per_page, missing=True)
    from .collection import CATALOG_SCOPE_SQL

    finish_sql = (
        "EXISTS (SELECT 1 FROM variants v2 "
        "JOIN printings p2 ON p2.scryfall_id = v2.scryfall_id "
        f"WHERE {GROUP_KEY_SQL.replace('p.', 'p2.')} = group_key "
        "AND v2.finish = :finish)"
    )
    where, params = _filters(
        q,
        set_code,
        finish,
        language,
        rarity,
        kind,
        finish_sql=finish_sql,
        color=color,
        card_type=card_type,
        cmc_min=cmc_min,
        cmc_max=cmc_max,
    )
    # "Sin ninguna copia": grupos de los que no tienes NADA (ningun acabado ni
    # idioma). Se filtra sobre el total de unidades del grupo.
    if kind == "none":
        where += " AND owned_total = 0"
    # "Todo" incluye las artes que faltan (salvo filtros solo de cartas).
    include_art = include_art and not kind and not _art_blocked(
        finish=finish, language=language, rarity=rarity, color=color,
        card_type=card_type, cmc_min=cmc_min, cmc_max=cmc_max,
    )
    params["target"] = int(target_quantity)
    ignored_clause = "" if include_ignored else (
        " AND NOT EXISTS (SELECT 1 FROM ignored_groups ig"
        "                 WHERE ig.group_key = c.group_key AND ig.finish = c.finish)"
    )
    order = {
        "name": "name COLLATE NOCASE, set_code, collector_number_sort, collector_number",
        "set": "set_code, collector_number_sort, collector_number",
        "price": "price_eur DESC NULLS LAST",
        "language": "languages, name COLLATE NOCASE",
    }.get(sort, "name COLLATE NOCASE")

    inner = f"""
        WITH owned AS (
            SELECT {GROUP_KEY_SQL} AS group_key, v.finish AS finish,
                   SUM(ci.quantity) AS qty
            FROM collection_items ci
            JOIN variants v ON v.id = ci.variant_id
            JOIN printings p ON p.scryfall_id = v.scryfall_id
            WHERE ci.counts_as_owned = 1
            GROUP BY group_key, finish
        ),
        catalog AS (
            SELECT {GROUP_KEY_SQL} AS group_key, v.finish AS finish,
                   MIN(p.name) AS name, MIN(p.printed_name) AS printed_name,
                   MIN(p.set_code) AS set_code, MIN(p.set_name) AS set_name,
                   MIN(p.collector_number) AS collector_number,
                   MIN(p.collector_number_sort) AS collector_number_sort,
                   MIN(p.rarity) AS rarity,
                   MIN(p.color_identity) AS color_identity,
                   MIN(p.type_line) AS type_line,
                   MIN(p.cmc) AS cmc,
                   MIN(CASE WHEN v.language = 'en' THEN p.image_normal END) AS image_en,
                   MIN(p.image_normal) AS image_any,
                   MIN(CASE WHEN v.language = 'en' THEN p.scryfall_id END) AS scryfall_en,
                   MIN(p.scryfall_id) AS scryfall_any,
                   MAX(p.is_token) AS is_token, MAX(p.is_emblem) AS is_emblem,
                   MIN(v.price_eur) AS price_eur,
                   GROUP_CONCAT(DISTINCT v.language) AS languages
            FROM variants v
            JOIN printings p ON p.scryfall_id = v.scryfall_id
            WHERE {CATALOG_SCOPE_SQL}
            GROUP BY group_key, finish
        )
        SELECT c.group_key AS group_key, c.finish AS finish,
               c.name AS name, c.printed_name AS printed_name,
               c.set_code AS set_code, c.set_name AS set_name,
               c.collector_number AS collector_number,
               c.collector_number_sort AS collector_number_sort,
               c.rarity AS rarity, c.color_identity AS color_identity,
               c.type_line AS type_line, c.cmc AS cmc,
               c.image_en AS image_en, c.image_any AS image_any,
               c.scryfall_en AS scryfall_en, c.scryfall_any AS scryfall_any,
               c.is_token AS is_token, c.is_emblem AS is_emblem,
               c.price_eur AS price_eur, c.languages AS languages,
               COALESCE(o.qty, 0) AS units,
               (SELECT COALESCE(SUM(o2.qty), 0) FROM owned o2
                 WHERE o2.group_key = c.group_key) AS group_owned
        FROM catalog c
        LEFT JOIN owned o ON o.group_key = c.group_key AND o.finish = c.finish
        WHERE COALESCE(o.qty, 0) < :target {ignored_clause}
    """
    base = f"""
        SELECT group_key, MIN(name) AS name, MIN(printed_name) AS printed_name,
               MIN(set_code) AS set_code, MIN(set_name) AS set_name,
               MIN(collector_number) AS collector_number,
               MIN(collector_number_sort) AS collector_number_sort,
               MIN(rarity) AS rarity, MIN(color_identity) AS color_identity,
               MIN(type_line) AS type_line, MIN(cmc) AS cmc,
               MIN(image_en) AS image_en,
               MIN(image_any) AS image_any, MIN(scryfall_en) AS scryfall_en,
               MIN(scryfall_any) AS scryfall_any, MAX(is_token) AS is_token,
               MAX(is_emblem) AS is_emblem, MIN(price_eur) AS price_eur,
               GROUP_CONCAT(DISTINCT languages) AS languages,
               MAX(group_owned) AS owned_total
        FROM ({inner}) GROUP BY group_key
    """
    page = max(1, int(page))
    per_page = min(300, max(1, int(per_page)))

    # La base (catalogo agrupado) es la parte cara: se materializa UNA vez en una
    # tabla temporal y de ahi salen el total y la pagina (antes se ejecutaba dos
    # veces la misma CTE). La tabla temporal vive en la conexion de la peticion.
    conn.execute("DROP TABLE IF EXISTS temp._missing_base")
    conn.execute(
        f"CREATE TEMP TABLE _missing_base AS {base}",
        {"target": params["target"]},
    )
    try:
        if include_art:
            rows = db.rows_to_dicts(
                conn.execute(
                    f"SELECT * FROM _missing_base base WHERE 1=1 {where} ORDER BY {order}",
                    params,
                ).fetchall()
            )
            total = len(rows)
        else:
            total = conn.execute(
                f"SELECT COUNT(*) AS n FROM _missing_base base WHERE 1=1 {where}", params
            ).fetchone()["n"]
            rows = db.rows_to_dicts(
                conn.execute(
                    f"SELECT * FROM _missing_base base WHERE 1=1 {where} "
                    f"ORDER BY {order} LIMIT :limit OFFSET :offset",
                    {**params, "limit": per_page, "offset": (page - 1) * per_page},
                ).fetchall()
            )
    finally:
        conn.execute("DROP TABLE IF EXISTS temp._missing_base")

    if include_art:
        art_items = _art_page(
            conn, owned=False, kind="art", q=q, set_code=set_code,
            sort=sort, page=1, per_page=100000, missing=True,
        )["items"]
        merged = _merge_rows(rows, art_items, sort)
        start = (page - 1) * per_page
        items = merged[start:start + per_page]
        _enrich_missing_rows(conn, [row for row in items if not row.get("artcard")],
                             target_quantity)
        return {"total": len(merged), "page": page, "per_page": per_page, "items": items}

    _enrich_missing_rows(conn, rows, target_quantity)
    return {"total": total, "page": page, "per_page": per_page, "items": rows}


#: CTE ligera para CONTAR faltantes sin construir el payload por fila.
_MISSING_COUNT_SQL = """
    WITH owned AS (
        SELECT {group_key} AS group_key, v.finish AS finish,
               SUM(ci.quantity) AS qty
        FROM collection_items ci
        JOIN variants v ON v.id = ci.variant_id
        JOIN printings p ON p.scryfall_id = v.scryfall_id
        WHERE ci.counts_as_owned = 1
        GROUP BY group_key, finish
    ),
    catalog AS (
        SELECT {group_key} AS group_key, v.finish AS finish,
               GROUP_CONCAT(DISTINCT v.language) AS languages
        FROM variants v
        JOIN printings p ON p.scryfall_id = v.scryfall_id
        WHERE {scope}
        GROUP BY group_key, finish
    )
    SELECT COUNT(DISTINCT c.group_key) AS total,
           COUNT(DISTINCT CASE WHEN (',' || c.languages || ',') LIKE :lang_like
                               THEN c.group_key END) AS lang_total,
           COUNT(DISTINCT CASE WHEN (',' || c.languages || ',') LIKE '%,en,%'
                               THEN c.group_key END) AS en_total
    FROM catalog c
    LEFT JOIN owned o ON o.group_key = c.group_key AND o.finish = c.finish
    WHERE COALESCE(o.qty, 0) < :target
      AND NOT EXISTS (SELECT 1 FROM ignored_groups ig
                      WHERE ig.group_key = c.group_key AND ig.finish = c.finish)
"""


def count_missing_groups(conn, target_quantity: int = 1, language: str | None = None) -> int:
    """Numero de impresiones con algun acabado por debajo del objetivo.

    Misma cifra que `missing_groups(...)["total"]`, pero con una consulta ligera
    (solo COUNT, sin nombre/imagen/precio ni payload de acabados).
    """
    from .collection import CATALOG_SCOPE_SQL

    sql = _MISSING_COUNT_SQL.format(group_key=GROUP_KEY_SQL, scope=CATALOG_SCOPE_SQL)
    row = conn.execute(
        sql,
        {
            "target": int(target_quantity),
            "lang_like": f"%,{language or ''},%",
        },
    ).fetchone()
    if language is None:
        return int(row["total"])
    if language == "en":
        return int(row["en_total"])
    return int(row["lang_total"])


def count_missing_groups_by_finish(conn, target_quantity: int = 1) -> dict:
    """Grupos con cada acabado pendiente: `{nonfoil: n, foil: m}`.

    Un grupo puede estar pendiente de los dos acabados a la vez; por eso
    `nonfoil + foil` puede superar al total de tarjetas faltantes (la diferencia
    son los grupos a los que les falta nonfoil Y foil). Misma definicion que
    `missing_groups(...).items[].missing_finishes` (con ignoradas excluidas).
    """
    from .collection import CATALOG_SCOPE_SQL

    sql = f"""
        WITH owned AS (
            SELECT {GROUP_KEY_SQL} AS group_key, v.finish AS finish,
                   SUM(ci.quantity) AS qty
            FROM collection_items ci
            JOIN variants v ON v.id = ci.variant_id
            JOIN printings p ON p.scryfall_id = v.scryfall_id
            WHERE ci.counts_as_owned = 1
            GROUP BY group_key, finish
        ),
        catalog AS (
            SELECT {GROUP_KEY_SQL} AS group_key, v.finish AS finish
            FROM variants v
            JOIN printings p ON p.scryfall_id = v.scryfall_id
            WHERE {CATALOG_SCOPE_SQL}
            GROUP BY group_key, finish
        )
        SELECT COUNT(DISTINCT CASE WHEN c.finish = 'nonfoil' THEN c.group_key END) AS nonfoil,
               COUNT(DISTINCT CASE WHEN c.finish = 'foil' THEN c.group_key END) AS foil
        FROM catalog c
        LEFT JOIN owned o ON o.group_key = c.group_key AND o.finish = c.finish
        WHERE COALESCE(o.qty, 0) < :target
          AND NOT EXISTS (SELECT 1 FROM ignored_groups ig
                          WHERE ig.group_key = c.group_key AND ig.finish = c.finish)
    """
    row = conn.execute(sql, {"target": int(target_quantity)}).fetchone()
    return {"nonfoil": int(row["nonfoil"] or 0), "foil": int(row["foil"] or 0)}


def count_missing_groups_by_language(
    conn, target_quantity: int = 1, languages: tuple[str, ...] = ("en",)
) -> dict:
    """Conteo ligero en UNA pasada: `{total: n, "en": m, ...}`."""
    if tuple(languages) != ("en",):
        return {
            "total": count_missing_groups(conn, target_quantity),
            **{
                lang: count_missing_groups(conn, target_quantity, language=lang)
                for lang in languages
            },
        }
    from .collection import CATALOG_SCOPE_SQL

    sql = _MISSING_COUNT_SQL.format(group_key=GROUP_KEY_SQL, scope=CATALOG_SCOPE_SQL)
    row = conn.execute(sql, {"target": int(target_quantity), "lang_like": "%,"}).fetchone()
    return {"total": int(row["total"]), "en": int(row["en_total"])}


# --------------------------------------------------------------------------
# Ignoradas por grupo (una fila por impresion con acabados ignorados)
# --------------------------------------------------------------------------
def is_ignored(conn, group_key_value: str, finish: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM ignored_groups WHERE group_key=? AND finish=?",
            (group_key_value, finish),
        ).fetchone()
        is not None
    )


def _describe_group(conn, group_key_value: str) -> str:
    if str(group_key_value).startswith("art:"):
        tail = str(group_key_value).split(":", 1)[1]
        if tail.isdigit():
            row = conn.execute(
                "SELECT name, set_code, collector_number FROM artcard_review WHERE id = ?",
                (int(tail),),
            ).fetchone()
            if row and row["name"]:
                return (f"{row['name']} · {str(row['set_code'] or '').upper()} "
                        f"{row['collector_number']} (arte)")
    row = conn.execute(
        f"""SELECT MIN(p.name) AS name, MIN(p.set_code) AS set_code,
                   MIN(p.collector_number) AS number
            FROM variants v JOIN printings p ON p.scryfall_id = v.scryfall_id
            WHERE {GROUP_KEY_SQL} = ?""",
        (group_key_value,),
    ).fetchone()
    if not row or not row["name"]:
        return group_key_value
    return f"{row['name']} · {str(row['set_code'] or '').upper()} {row['number']}"


_IGNORED_SEL = "group_key = :gk AND finish = :finish"


def ignore_group(
    conn, group_key_value: str, finish: str, reason: str | None = None, log: bool = True
) -> dict:
    sel_params = {"gk": group_key_value, "finish": finish}
    before = activity.snapshot(conn, "ignored_groups", _IGNORED_SEL, sel_params)
    conn.execute(
        """INSERT INTO ignored_groups (group_key, finish, reason, created_at)
           VALUES (?,?,?,?)
           ON CONFLICT(group_key, finish) DO UPDATE SET reason=excluded.reason""",
        (group_key_value, finish, reason, db.now_iso()),
    )
    result = {"group_key": group_key_value, "finish": finish, "ignored": True}
    if log:
        after = activity.snapshot(conn, "ignored_groups", _IGNORED_SEL, sel_params)
        activity_id = activity.record(
            conn,
            "ignore_group",
            f"No me interesa: {_describe_group(conn, group_key_value)} ({finish})",
            before={"ignored_groups": before},
            after={"ignored_groups": after},
        )
        if activity_id:
            result["activity_id"] = activity_id
    return result


def restore_group(conn, group_key_value: str, finish: str, log: bool = True) -> dict:
    sel_params = {"gk": group_key_value, "finish": finish}
    before = activity.snapshot(conn, "ignored_groups", _IGNORED_SEL, sel_params)
    conn.execute(
        "DELETE FROM ignored_groups WHERE group_key=? AND finish=?", (group_key_value, finish)
    )
    result = {"group_key": group_key_value, "finish": finish, "ignored": False}
    if log and before:
        activity_id = activity.record(
            conn,
            "restore_group",
            f"Restaurada en faltantes: {_describe_group(conn, group_key_value)} ({finish})",
            before={"ignored_groups": before},
            after={"ignored_groups": []},
        )
        if activity_id:
            result["activity_id"] = activity_id
    return result


def restore_group_all(conn, group_key_value: str, log: bool = True) -> dict:
    """Restaura TODOS los acabados ignorados de un grupo."""
    before = activity.snapshot(
        conn, "ignored_groups", "group_key = :gk", {"gk": group_key_value}
    )
    cur = conn.execute("DELETE FROM ignored_groups WHERE group_key=?", (group_key_value,))
    restored = cur.rowcount or 0
    result = {"group_key": group_key_value, "restored": restored}
    if log and restored:
        finishes = ", ".join(sorted({r["finish"] for r in before}))
        activity_id = activity.record(
            conn,
            "restore_group",
            f"Restaurada en faltantes: {_describe_group(conn, group_key_value)} ({finishes})",
            before={"ignored_groups": before},
            after={"ignored_groups": []},
        )
        if activity_id:
            result["activity_id"] = activity_id
    return result


def list_ignored_groups(
    conn,
    limit: int = 100,
    offset: int = 0,
    q: str | None = None,
    set_code: str | None = None,
    finish: str | None = None,
    language: str | None = None,
    color: str | None = None,
    card_type: str | None = None,
    cmc_min=None,
    cmc_max=None,
) -> dict:
    where, params = [], {}
    if q:
        where.append("name LIKE :q")
        params["q"] = f"%{q}%"
    if set_code:
        where.append("set_code = :set_code")
        params["set_code"] = set_code.lower()
    if finish:
        where.append("(',' || finishes || ',') LIKE :finish_like")
        params["finish_like"] = f"%,{finish},%"
    if language:
        where.append("(',' || languages || ',') LIKE :lang_like")
        params["lang_like"] = f"%,{language},%"
    if color:
        color = color.strip()
        if color == "multicolor":
            where.append("(json_valid(color_identity) AND json_array_length(color_identity) > 1)")
        elif color == "colorless":
            where.append(
                "(color_identity IS NULL OR color_identity IN ('', '[]') OR "
                "(json_valid(color_identity) AND json_array_length(color_identity) = 0))"
            )
        else:
            where.append(
                "(json_valid(color_identity) AND EXISTS ("
                "SELECT 1 FROM json_each(color_identity) WHERE json_each.value = :color))"
            )
            params["color"] = color.upper()
    if card_type:
        where.append("upper(COALESCE(type_line, '')) LIKE :type_like")
        params["type_like"] = f"%{card_type.strip().upper()}%"
    if cmc_min not in (None, ""):
        where.append("COALESCE(cmc, 0) >= :cmc_min")
        params["cmc_min"] = float(cmc_min)
    if cmc_max not in (None, ""):
        where.append("COALESCE(cmc, 0) <= :cmc_max")
        params["cmc_max"] = float(cmc_max)
    clause = (" WHERE " + " AND ".join(where)) if where else ""

    base = f"""
        SELECT ig.group_key AS group_key,
               GROUP_CONCAT(DISTINCT ig.finish) AS finishes,
               MIN(ig.reason) AS reason, MIN(ig.created_at) AS created_at,
               MIN(p.name) AS name, MIN(p.set_code) AS set_code,
               MIN(p.collector_number) AS collector_number,
               MIN(p.collector_number_sort) AS collector_number_sort,
               MIN(p.rarity) AS rarity,
               MIN(p.color_identity) AS color_identity,
               MIN(p.type_line) AS type_line,
               MIN(p.cmc) AS cmc,
               MIN(CASE WHEN v.language = 'en' THEN p.image_normal END) AS image_en,
               MIN(p.image_normal) AS image_any,
               MIN(CASE WHEN v.language = 'en' THEN p.scryfall_id END) AS scryfall_en,
               MIN(p.scryfall_id) AS scryfall_any,
               MIN(v.price_eur) AS price_eur,
               GROUP_CONCAT(DISTINCT v.language) AS languages
        FROM ignored_groups ig
        JOIN variants v ON v.finish = ig.finish
        JOIN printings p ON p.scryfall_id = v.scryfall_id
        WHERE {GROUP_KEY_SQL} = ig.group_key
        GROUP BY ig.group_key
    """
    limit = max(1, min(500, int(limit)))
    offset = max(0, int(offset))
    rows = db.rows_to_dicts(
        conn.execute(
            f"SELECT * FROM ({base}) base{clause} "
            "ORDER BY name COLLATE NOCASE, set_code, collector_number_sort, collector_number",
            params,
        ).fetchall()
    )
    for row in rows:
        row["image_normal"] = row["image_en"] or row["image_any"]
        row["scryfall_id"] = row["scryfall_en"] or row["scryfall_any"]
        row["finishes"] = sorted(set((row["finishes"] or "").split(",")) - {""})
        row["languages"] = sorted(set((row["languages"] or "").split(",")) - {""})

    # Artes descartadas: se guardan como 'art:<id>' en ignored_groups y no
    # salen en la consulta de cartas (no estan en printings).
    art_ids = []
    for item in conn.execute(
        "SELECT group_key FROM ignored_groups WHERE group_key LIKE 'art:%'"
    ):
        tail = str(item["group_key"]).split(":", 1)[1]
        if tail.isdigit():
            art_ids.append(int(tail))
    art_items = []
    if art_ids and not _art_blocked(
        finish=finish, language=language, color=color, card_type=card_type,
        cmc_min=cmc_min, cmc_max=cmc_max,
    ):
        art_items = _art_page(
            conn, owned=False, kind="art", q=q, set_code=set_code,
            sort="name", page=1, per_page=100000, only_ids=art_ids,
        )["items"]

    merged = _merge_rows(rows, art_items, "name")
    total = len(merged)
    items = merged[offset:offset + limit]
    return {
        "total": total,
        "items": items,
        "limit": limit,
        "offset": offset,
        "page": offset // limit + 1,
        "per_page": limit,
    }


def ignore_variant(conn, variant_id: int, reason: str | None = None) -> dict:
    gk = group_key(conn, variant_id)
    finish = variant_finish(conn, variant_id)
    if not gk or not finish:
        raise ValueError("Variante no encontrada")
    return ignore_group(conn, gk, finish, reason)


def restore_variant(conn, variant_id: int) -> dict:
    gk = group_key(conn, variant_id)
    finish = variant_finish(conn, variant_id)
    if not gk or not finish:
        raise ValueError("Variante no encontrada")
    return restore_group(conn, gk, finish)
