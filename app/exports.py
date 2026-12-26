# SPDX-License-Identifier: MIT
"""Exportacion de cartas en formatos compatibles con otras apps.

Perfiles:

  own              formato propio de ff-mtg (el de siempre)
  manabox          CSV de ManaBox (Name, Set code, Foil=normal|foil, ...)
  moxfield         CSV para Moxfield (Edition = codigo de set, Foil vacio|foil|etched)
  archidekt        CSV para Archidekt (Finish = Normal|Foil|Etched, Condition = NM/LP/...)
  deckbox          CSV para Deckbox (Edition nombre + Edition Code, Condition en ingles)
  cardmarket_api   CSV de la API de Cardmarket (; y BOM): idProduct;amount;price;idLanguage;...
  cardmarket_list  listado de Cardmarket (coma): Name,Set,Language,Condition,Quantity,...

Todos los CSV salen en UTF-8 (el servidor antepone el BOM) y se pueden volver a
importar con `transfer.import_collection_csv`.
"""

from __future__ import annotations

import csv
import io
import json

from . import groups
from .variants import (
    CARDMARKET_LANGUAGES,
    condition_cardmarket,
    condition_english,
    condition_short,
    language_english,
)

OWN_COLUMNS = [
    "scryfall_id",
    "finish",
    "language",
    "quantity",
    "condition",
    "purchase_price",
    "currency",
    "notes",
]

MANABOX_COLUMNS = [
    "Name", "Set code", "Set name", "Collector number", "Foil", "Rarity", "Quantity",
    "ManaBox ID", "Scryfall ID", "Purchase price", "Misprint", "Altered", "Signed",
    "Condition", "Language", "Proxy", "Purchase price currency", "Added",
]

MOXFIELD_COLUMNS = [
    "Count", "Tradelist Count", "Name", "Edition", "Condition", "Language", "Foil",
    "Tags", "Last Modified", "Collector Number", "Alter", "Proxy", "Purchase Price",
]

ARCHIDEKT_COLUMNS = [
    "Quantity", "Name", "Finish", "Condition", "Date Added", "Language", "Purchase Price",
    "Tags", "Edition Name", "Edition Code", "Multiverse Id", "Scryfall ID",
    "Collector Number",
]

DECKBOX_COLUMNS = [
    "Count", "Tradelist Count", "Name", "Edition", "Edition Code", "Card Number",
    "Condition", "Language", "Foil", "Signed", "Artist Proof", "Altered Art", "Misprint",
    "Promo", "Textless", "Printing Id", "Printing Note", "Tags", "My Price", "Cost",
    "Rarity", "Price", "TcgPlayer ID", "Scryfall ID",
]

CARDMARKET_API_COLUMNS = [
    "idProduct", "amount", "price", "idLanguage", "condition", "isFoil", "isSigned",
    "isAltered", "isPlayset", "isReverseHolo", "isFirstEd", "comments",
]

CARDMARKET_LIST_COLUMNS = [
    "Name", "Set", "Language", "Condition", "Quantity", "Price", "Comment", "IsFoil",
    "IsSigned",
]

#: id de perfil -> etiqueta y delimitador.
PROFILES: dict[str, dict] = {
    "own": {"label": "Propio (ff-mtg)", "delimiter": ","},
    "manabox": {"label": "ManaBox", "delimiter": ","},
    "moxfield": {"label": "Moxfield", "delimiter": ","},
    "archidekt": {"label": "Archidekt", "delimiter": ","},
    "deckbox": {"label": "Deckbox", "delimiter": ","},
    "cardmarket_api": {"label": "Cardmarket API", "delimiter": ";"},
    "cardmarket_list": {"label": "Cardmarket listado", "delimiter": ","},
}

_ALIASES = {
    "": "own", "own": "own", "propio": "own", "ffmtg": "own", "ff-mtg": "own", "default": "own",
    "manabox": "manabox", "mana box": "manabox", "mana_box": "manabox",
    "moxfield": "moxfield",
    "archidekt": "archidekt",
    "deckbox": "deckbox",
    "cardmarket_api": "cardmarket_api", "cardmarket api": "cardmarket_api", "mkm_api": "cardmarket_api",
    "cardmarket_list": "cardmarket_list", "cardmarket list": "cardmarket_list",
    "cardmarket_listado": "cardmarket_list", "cardmarket": "cardmarket_list", "mkm": "cardmarket_list",
}

_FINISH_MANABOX = {"nonfoil": "normal", "foil": "foil", "etched": "etched"}
_FINISH_MOXFIELD = {"nonfoil": "", "foil": "foil", "etched": "etched"}
_FINISH_ARCHIDEKT = {"nonfoil": "Normal", "foil": "Foil", "etched": "Etched"}


def resolve_profile(format_id: str | None) -> str:
    key = (format_id or "").strip().lower()
    if key in _ALIASES:
        return _ALIASES[key]
    if key in PROFILES:
        return key
    raise ValueError(
        f"Formato de exportación no válido: {format_id!r}. "
        f"Disponibles: {', '.join(PROFILES)}"
    )


def profiles_payload() -> list[dict]:
    return [
        {"id": key, "label": item["label"], "delimiter": item["delimiter"]}
        for key, item in PROFILES.items()
    ]


# --------------------------------------------------------------------------
# Lectura de filas (coleccion / repetidas / faltantes)
# --------------------------------------------------------------------------
_COLLECTION_SQL = """
    WITH grp AS (
        SELECT p2.set_code || '|' || p2.collector_number || '|' ||
               COALESCE(p2.oracle_id, '') AS gk,
               SUM(ci2.quantity) AS q
        FROM collection_items ci2
        JOIN variants v2 ON v2.id = ci2.variant_id
        JOIN printings p2 ON p2.scryfall_id = v2.scryfall_id
        WHERE ci2.counts_as_owned = 1
        GROUP BY gk
    )
    SELECT p.name AS name, p.set_code AS set_code, p.set_name AS set_name,
           p.collector_number AS collector_number, p.rarity AS rarity,
           p.scryfall_id AS scryfall_id, p.promo AS promo, p.textless AS textless,
           p.raw_json AS raw_json,
           v.finish AS finish, v.language AS language, v.price_eur AS price_eur,
           ci.id AS item_id, ci.quantity AS quantity, ci.condition AS condition,
           ci.purchase_price AS purchase_price, ci.purchase_currency AS currency,
           ci.manabox_id AS manabox_id, ci.misprint AS misprint, ci.altered AS altered,
           ci.signed AS signed, ci.proxy AS proxy, ci.added_at AS added_at,
           ci.updated_at AS updated_at, ci.notes AS notes,
           grp.gk AS group_key, grp.q AS group_qty
    FROM collection_items ci
    JOIN variants v ON v.id = ci.variant_id
    JOIN printings p ON p.scryfall_id = v.scryfall_id
    JOIN grp ON grp.gk = p.set_code || '|' || p.collector_number || '|' ||
                          COALESCE(p.oracle_id, '')
    WHERE ci.counts_as_owned = 1
    ORDER BY p.name COLLATE NOCASE, p.set_code, p.collector_number_sort, p.collector_number
"""


def collection_rows(conn, repeated: bool = False) -> list[dict]:
    rows = [dict(r) for r in conn.execute(_COLLECTION_SQL).fetchall()]
    if repeated:
        rows = [r for r in rows if int(r.get("group_qty") or 0) > 1]
    return rows


def missing_rows(conn, target_quantity: int = 1) -> list[dict]:
    rows: list[dict] = []
    page = 1
    while True:
        data = groups.missing_groups(
            conn, target_quantity=target_quantity, page=page, per_page=300
        )
        for item in data["items"]:
            languages = item.get("languages") or []
            language = "en" if "en" in languages else (languages[0] if languages else "en")
            for finish_data in item.get("finishes") or []:
                if not finish_data.get("missing"):
                    continue
                rows.append(
                    {
                        "name": item["name"],
                        "set_code": item["set_code"],
                        "set_name": item.get("set_name"),
                        "collector_number": item.get("collector_number"),
                        "rarity": item.get("rarity"),
                        "scryfall_id": item.get("scryfall_id"),
                        "promo": 0,
                        "textless": 0,
                        "raw_json": None,
                        "finish": finish_data["finish"],
                        "language": language,
                        "price_eur": finish_data.get("price"),
                        "item_id": None,
                        "quantity": max(1, int(target_quantity) - int(finish_data.get("owned") or 0)),
                        "condition": "near_mint",
                        "purchase_price": None,
                        "currency": "EUR",
                        "manabox_id": None,
                        "misprint": 0,
                        "altered": 0,
                        "signed": 0,
                        "proxy": 0,
                        "added_at": None,
                        "updated_at": None,
                        "notes": None,
                        "group_key": item["group_key"],
                        "group_qty": 0,
                    }
                )
        if page * 300 >= data["total"]:
            break
        page += 1
    return rows


def _raw_field(row: dict, key: str):
    raw = row.get("raw_json")
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return data.get(key)


def _cardmarket_id(row: dict) -> int:
    value = _raw_field(row, "cardmarket_id")
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _multiverse_id(row: dict) -> str:
    value = _raw_field(row, "multiverse_ids")
    if isinstance(value, list) and value:
        return str(value[0])
    return ""


def _tcgplayer_id(row: dict) -> str:
    value = _raw_field(row, "tcgplayer_id")
    return "" if value in (None, "") else str(value)


def _price_value(row: dict):
    """Precio a exportar en formatos que no son de compra: mercado o, si no, coste."""
    if row.get("price_eur") is not None:
        return round(float(row["price_eur"]), 2)
    if row.get("purchase_price") is not None:
        return round(float(row["purchase_price"]), 2)
    return None


def _fmt_price(value) -> str:
    if value is None or value == "":
        return ""
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return ""


# --------------------------------------------------------------------------
# Mapeo por perfil
# --------------------------------------------------------------------------
def _row_own(r: dict) -> dict:
    return {
        "scryfall_id": r["scryfall_id"],
        "finish": r["finish"],
        "language": r["language"],
        "quantity": r["quantity"],
        "condition": r.get("condition") or "near_mint",
        "purchase_price": "" if r.get("purchase_price") is None else r["purchase_price"],
        "currency": r.get("currency") or "EUR",
        "notes": r.get("notes") or "",
    }


def _row_manabox(r: dict) -> dict:
    return {
        "Name": r["name"],
        "Set code": r["set_code"],
        "Set name": r.get("set_name") or "",
        "Collector number": r.get("collector_number") or "",
        "Foil": _FINISH_MANABOX.get(r["finish"], r["finish"]),
        "Rarity": r.get("rarity") or "",
        "Quantity": r["quantity"],
        "ManaBox ID": r.get("manabox_id") or "",
        "Scryfall ID": r["scryfall_id"],
        "Purchase price": _fmt_price(r.get("purchase_price")),
        "Misprint": int(r.get("misprint") or 0),
        "Altered": int(r.get("altered") or 0),
        "Signed": int(r.get("signed") or 0),
        "Condition": r.get("condition") or "near_mint",
        "Language": r["language"],
        "Proxy": int(r.get("proxy") or 0),
        "Purchase price currency": r.get("currency") or "EUR",
        "Added": r.get("added_at") or "",
    }


def _row_moxfield(r: dict) -> dict:
    return {
        "Count": r["quantity"],
        "Tradelist Count": 0,
        "Name": r["name"],
        "Edition": r["set_code"],
        "Condition": condition_english(r.get("condition")),
        "Language": language_english(r["language"]),
        "Foil": _FINISH_MOXFIELD.get(r["finish"], ""),
        "Tags": r.get("notes") or "",
        "Last Modified": r.get("updated_at") or r.get("added_at") or "",
        "Collector Number": r.get("collector_number") or "",
        "Alter": int(r.get("altered") or 0),
        "Proxy": int(r.get("proxy") or 0),
        "Purchase Price": _fmt_price(r.get("purchase_price")),
    }


def _row_archidekt(r: dict) -> dict:
    return {
        "Quantity": r["quantity"],
        "Name": r["name"],
        "Finish": _FINISH_ARCHIDEKT.get(r["finish"], "Normal"),
        "Condition": condition_short(r.get("condition")),
        "Date Added": r.get("added_at") or "",
        "Language": language_english(r["language"]),
        "Purchase Price": _fmt_price(r.get("purchase_price")),
        "Tags": r.get("notes") or "",
        "Edition Name": r.get("set_name") or "",
        "Edition Code": r["set_code"],
        "Multiverse Id": _multiverse_id(r),
        "Scryfall ID": r["scryfall_id"],
        "Collector Number": r.get("collector_number") or "",
    }


def _row_deckbox(r: dict) -> dict:
    return {
        "Count": r["quantity"],
        "Tradelist Count": 0,
        "Name": r["name"],
        "Edition": r.get("set_name") or r["set_code"],
        "Edition Code": r["set_code"],
        "Card Number": r.get("collector_number") or "",
        "Condition": condition_english(r.get("condition")),
        "Language": language_english(r["language"]),
        "Foil": "foil" if r["finish"] in ("foil", "etched") else "",
        "Signed": int(r.get("signed") or 0),
        "Artist Proof": 0,
        "Altered Art": int(r.get("altered") or 0),
        "Misprint": int(r.get("misprint") or 0),
        "Promo": int(r.get("promo") or 0),
        "Textless": int(r.get("textless") or 0),
        "Printing Id": "",
        "Printing Note": r.get("notes") or "",
        "Tags": "",
        "My Price": _fmt_price(_price_value(r)),
        "Cost": _fmt_price(r.get("purchase_price")),
        "Rarity": r.get("rarity") or "",
        "Price": _fmt_price(r.get("price_eur")),
        "TcgPlayer ID": _tcgplayer_id(r),
        "Scryfall ID": r["scryfall_id"],
    }


def _cardmarket_language_id(code: str) -> int:
    if code == "zhs":
        return 11
    for lang_id, lang_code in CARDMARKET_LANGUAGES.items():
        if lang_code == code:
            return lang_id
    return 1


def _row_cardmarket_api(r: dict) -> dict:
    return {
        "idProduct": _cardmarket_id(r),
        "amount": r["quantity"],
        "price": _fmt_price(_price_value(r)) or "0.00",
        "idLanguage": _cardmarket_language_id(r["language"]),
        "condition": condition_cardmarket(r.get("condition")),
        "isFoil": 1 if r["finish"] in ("foil", "etched") else 0,
        "isSigned": int(r.get("signed") or 0),
        "isAltered": int(r.get("altered") or 0),
        "isPlayset": 0,
        "isReverseHolo": 0,
        "isFirstEd": 0,
        "comments": r.get("notes") or "",
    }


def _row_cardmarket_list(r: dict) -> dict:
    return {
        "Name": r["name"],
        "Set": r["set_code"],
        "Language": language_english(r["language"]),
        "Condition": condition_english(r.get("condition")),
        "Quantity": r["quantity"],
        "Price": _fmt_price(_price_value(r)),
        "Comment": r.get("notes") or "",
        "IsFoil": "Y" if r["finish"] in ("foil", "etched") else "N",
        "IsSigned": "Y" if r.get("signed") else "N",
    }


_WRITERS = {
    "own": (OWN_COLUMNS, _row_own),
    "manabox": (MANABOX_COLUMNS, _row_manabox),
    "moxfield": (MOXFIELD_COLUMNS, _row_moxfield),
    "archidekt": (ARCHIDEKT_COLUMNS, _row_archidekt),
    "deckbox": (DECKBOX_COLUMNS, _row_deckbox),
    "cardmarket_api": (CARDMARKET_API_COLUMNS, _row_cardmarket_api),
    "cardmarket_list": (CARDMARKET_LIST_COLUMNS, _row_cardmarket_list),
}


def _to_csv(columns: list[str], rows: list[dict], delimiter: str) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer, fieldnames=columns, delimiter=delimiter, extrasaction="ignore",
        lineterminator="\n",
    )
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue()


def export_cards(
    conn,
    format_id: str | None = None,
    scope: str = "collection",
    repeated: bool = False,
    target_quantity: int = 1,
) -> dict:
    """Genera el CSV del perfil pedido para coleccion, repetidas o faltantes."""
    fmt = resolve_profile(format_id)
    columns, mapper = _WRITERS[fmt]
    delimiter = PROFILES[fmt]["delimiter"]
    warnings: list[str] = []

    if scope == "missing":
        source_rows = missing_rows(conn, target_quantity=target_quantity)
    else:
        source_rows = collection_rows(conn, repeated=repeated)

    mapped = [mapper(row) for row in source_rows]
    if scope == "collection" and repeated:
        warnings_note = f"{len(mapped)} filas de cartas repetidas"
        warnings.append(warnings_note)
    if fmt == "cardmarket_api":
        zero = sum(1 for row in source_rows if _cardmarket_id(row) == 0)
        if zero:
            warnings.append(
                f"{zero} fila(s) sin idProduct de Cardmarket (se exportan con 0)"
            )

    text = _to_csv(columns, mapped, delimiter)
    if scope == "missing":
        name = f"faltantes-{fmt}.csv"
    elif repeated:
        name = f"repetidas-{fmt}.csv"
    else:
        name = f"coleccion-{fmt}.csv" if fmt != "own" else "coleccion.csv"
    return {
        "format": fmt,
        "label": PROFILES[fmt]["label"],
        "filename": name,
        "text": text,
        "rows": len(mapped),
        "warnings": warnings,
    }
