# SPDX-License-Identifier: MIT
"""Import/export de coleccion, listas y copia completa en ZIP.

Formatos (todos UTF-8 con BOM para que Excel no rompa las tildes):

coleccion.csv
    scryfall_id,finish,language,quantity,condition,purchase_price,currency,notes

lista.csv (una lista)
    list_name,scryfall_id,finish,language,quantity,notes

listas.csv
    name,description

lista_elementos.csv (todas las listas)
    list_name,scryfall_id,finish,language,quantity,notes

ignoradas.csv
    scryfall_id,finish,language,reason

artcards.csv
    (el que exporta app.artcards)

ZIP completo: coleccion.csv, listas.csv, lista_elementos.csv, ignoradas.csv,
artcards.csv y metadatos.json.
"""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from datetime import datetime, timezone

from . import __version__, artcards, collection_ops, db, groups, history, lists
from .variants import (
    CARDMARKET_LANGUAGES,
    FINISHES,
    normalize_condition,
    normalize_finish,
    normalize_language,
)

COLLECTION_COLUMNS = [
    "scryfall_id",
    "finish",
    "language",
    "quantity",
    "condition",
    "purchase_price",
    "currency",
    "notes",
]
LIST_ITEM_COLUMNS = ["list_name", "scryfall_id", "finish", "language", "quantity", "notes"]
LIST_COLUMNS = ["name", "description"]
IGNORED_COLUMNS = ["group_key", "finish", "reason"]

MAX_ERRORS = 50


def _csv_text(rows: list[dict], columns: list[str]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue()


#: Alias de cabeceras (ManaBox, CSV propio y variantes con espacios/mayusculas).
HEADER_ALIASES = {
    "scryfall id": "scryfall_id",
    "scryfallid": "scryfall_id",
    "scryfall_id": "scryfall_id",
    "scryfall": "scryfall_id",
    "set code": "set_code",
    "setcode": "set_code",
    "set_code": "set_code",
    "set": "set_code",
    "edition": "set_code",
    "set name": "set_name",
    "set_name": "set_name",
    "collector number": "collector_number",
    "collectornumber": "collector_number",
    "collector_number": "collector_number",
    "collector #": "collector_number",
    "collector's number": "collector_number",
    "card number": "collector_number",
    "number": "collector_number",
    "num": "collector_number",
    "name": "name",
    "card name": "name",
    "card": "name",
    "nombre": "name",
    "foil": "finish",
    "finish": "finish",
    "printing": "finish",
    "is foil": "finish",
    "language": "language",
    "lang": "language",
    "idioma": "language",
    "quantity": "quantity",
    "qty": "quantity",
    "count": "quantity",
    "amount": "quantity",
    "cantidad": "quantity",
    "condition": "condition",
    "cond": "condition",
    "estado": "condition",
    "notes": "notes",
    "note": "notes",
    "tags": "notes",
    "comments": "notes",
    "notas": "notes",
    "purchase price": "purchase_price",
    "price": "purchase_price",
    "value": "purchase_price",
    "precio": "purchase_price",
    "purchase price currency": "currency",
    "currency": "currency",
    "moneda": "currency",
    "list name": "list_name",
    "listname": "list_name",
    "list_name": "list_name",
    "manabox id": "manabox_id",
    "variant": "variant",
    "owned": "owned",
    "signed gold": "signed_gold",
    "signed_gold": "signed_gold",
    "signed": "signed",
    "status": "status",
    "source": "source",
    "paired playable": "paired_playable",
    "description": "description",
    # `id` de otros gestores: solo se usa si es un UUID de Scryfall.
    "id": "candidate_id",
    # --- formatos de apps (ManaBox, Moxfield, Archidekt, Deckbox, Cardmarket) ---
    "edition code": "set_code",
    "edition name": "set_name",
    "date added": "added_at",
    "added": "added_at",
    "added_at": "added_at",
    "last modified": "updated_at",
    "tradelist count": "tradelist_count",
    "alter": "altered",
    "altered": "altered",
    "altered art": "altered",
    "misprint": "misprint",
    "proxy": "proxy",
    "promo": "promo",
    "textless": "textless",
    "artist proof": "artist_proof",
    "printing id": "printing_id",
    "printing note": "notes",
    "my price": "my_price",
    "cost": "purchase_price",
    "isfoil": "finish",
    "issigned": "signed",
    "isaltered": "altered",
    "isplayset": "playset",
    "isreverseholo": "reverse_holo",
    "isfirsted": "first_ed",
    "idproduct": "cardmarket_id",
    "cardmarket id": "cardmarket_id",
    "cardmarket_id": "cardmarket_id",
    "idlanguage": "language",
    "comment": "notes",
    "tcgplayer id": "tcgplayer_id",
    "multiverse id": "multiverse_id",
}

UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)

#: Cabeceras minimas para considerar que el CSV es de cartas.
REQUIRED_ANY = {"scryfall_id", "set_code", "collector_number"}


def normalize_header(name: str) -> str:
    text = (name or "").strip().lower().replace("_", " ").replace("-", " ")
    text = re.sub(r"\s+", " ", text)
    if text in HEADER_ALIASES:
        return HEADER_ALIASES[text]
    return text.replace(" ", "_")


def detect_delimiter(sample: str) -> str:
    counts = {",": sample.count(","), ";": sample.count(";"), "\t": sample.count("\t")}
    best = max(counts, key=counts.get)
    return best if counts[best] > 0 else ","


def parse_csv_rows(text: str, required_any: set[str] | None = None) -> tuple[list[dict], list[str]]:
    """Parsea CSV con BOM, delimitador , ; o tabulador y cabeceras normalizadas.

    Devuelve (filas, errores). Si el formato no se reconoce, el error explica
    las cabeceras detectadas y el formato esperado (no 94 errores mudos).
    `required_any`: si se indica, al menos una de esas cabeceras debe existir.
    """
    if not text or not text.strip():
        return [], ["El CSV está vacío"]
    clean = text.lstrip("\ufeff")
    first_line = clean.splitlines()[0] if clean.splitlines() else ""
    delimiter = detect_delimiter(first_line)
    reader = csv.DictReader(io.StringIO(clean), delimiter=delimiter)
    if not reader.fieldnames:
        return [], ["El CSV no tiene cabecera"]

    mapping: dict[str, str] = {}
    for name in reader.fieldnames:
        key = normalize_header(name)
        # Si dos columnas apuntan al mismo campo (p.ej. Deckbox trae Cost y
        # Price), se conserva la primera: es la mas especifica (coste real).
        if key in mapping.values():
            continue
        mapping[name] = key
    normalized = set(mapping.values())
    if required_any and not (set(required_any) & normalized):
        detected = ", ".join(str(n) for n in reader.fieldnames)
        expected = ", ".join(sorted(required_any))
        return [], [
            f"Formato no reconocido. Cabeceras detectadas: {detected}. "
            f"Esperado alguna de: {expected}."
        ]

    rows: list[dict] = []
    for raw in reader:
        rows.append({mapping[key]: value for key, value in raw.items() if key in mapping})
    return rows, []


def _parse_csv(text: str) -> tuple[list[dict], list[str]]:
    """Compatibilidad: mismo parser normalizado."""
    return parse_csv_rows(text)


def _int(value, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _float(value):
    text = str(value or "").strip().replace(",", ".")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _add_error(stats: dict, message: str) -> None:
    """Cuenta TODOS los errores; guarda solo una muestra (MAX_ERRORS)."""
    stats["error_count"] = stats.get("error_count", 0) + 1
    if len(stats["errors"]) < MAX_ERRORS:
        stats["errors"].append(message)


def _row_language(row: dict) -> str:
    """Idioma normalizado: codigo, nombre en ingles o id de Cardmarket (1..11)."""
    raw = row.get("language")
    text = str(raw or "").strip()
    if text.isdigit():
        return CARDMARKET_LANGUAGES.get(int(text), "en")
    return normalize_language(text or "en")


def _cardmarket_map(conn, cache: dict | None) -> dict[int, list[tuple[str, str]]]:
    """{cardmarket_id: [(scryfall_id, lang)]} desde raw_json (se calcula una vez)."""
    if cache is not None and "cm" in cache:
        return cache["cm"]
    mapping: dict[int, list[tuple[str, str]]] = {}
    rows = conn.execute(
        """SELECT scryfall_id, lang,
                  json_extract(raw_json, '$.cardmarket_id') AS cm
           FROM printings
           WHERE raw_json IS NOT NULL AND is_stub = 0"""
    ).fetchall()
    for row in rows:
        value = row["cm"]
        if value in (None, ""):
            continue
        try:
            cm_id = int(value)
        except (TypeError, ValueError):
            continue
        mapping.setdefault(cm_id, []).append((row["scryfall_id"], row["lang"]))
    if cache is not None:
        cache["cm"] = mapping
    return mapping


def _resolve_scryfall_id(
    conn, row: dict, cache: dict | None = None
) -> tuple[str | None, str | None]:
    """Scryfall ID directo o resuelto por idProduct, set + número o set + nombre."""
    sid = (row.get("scryfall_id") or "").strip()
    if not sid:
        candidate = (row.get("candidate_id") or "").strip()
        if UUID_RE.match(candidate):
            sid = candidate
    if sid:
        if conn.execute("SELECT 1 FROM printings WHERE scryfall_id=?", (sid,)).fetchone():
            return sid, None
        return None, (
            f"no consta en el catálogo FF actual: {sid}; "
            "sincroniza o revisa el catálogo"
        )

    # Cardmarket API: idProduct -> scryfall_id via raw_json.cardmarket_id.
    cm_raw = str(row.get("cardmarket_id") or "").strip()
    if cm_raw:
        try:
            cm_id = int(float(cm_raw))
        except (TypeError, ValueError):
            return None, f"idProduct no válido: {cm_raw}"
        if cm_id > 0:
            candidates_cm = _cardmarket_map(conn, cache).get(cm_id) or []
            if candidates_cm:
                if len(candidates_cm) == 1:
                    return candidates_cm[0][0], None
                language = _row_language(row)
                by_lang = [
                    sid for sid, lang in candidates_cm
                    if normalize_language(lang) == language
                ]
                return (by_lang[0] if by_lang else candidates_cm[0][0]), None
            return None, f"idProduct de Cardmarket {cm_id} no está en el catálogo FF"

    set_code = (row.get("set_code") or "").strip().lower()
    number = str(row.get("collector_number") or "").strip()
    if not set_code:
        return None, "falta scryfall_id (y no hay set + número para resolverla)"

    candidates = []
    if number:
        candidates = conn.execute(
            """SELECT scryfall_id, name, lang FROM printings
               WHERE set_code = ? AND collector_number = ?""",
            (set_code, number),
        ).fetchall()
        if not candidates and number.isdigit():
            candidates = conn.execute(
                """SELECT scryfall_id, name, lang FROM printings
                   WHERE set_code = ? AND CAST(collector_number AS INTEGER) = ?""",
                (set_code, int(number)),
            ).fetchall()
    else:
        # Formatos sin número (Cardmarket listado): set + nombre.
        name_raw = (row.get("name") or "").strip()
        if name_raw:
            candidates = conn.execute(
                """SELECT scryfall_id, name, lang FROM printings
                   WHERE set_code = ? AND lower(name) = lower(?)""",
                (set_code, name_raw),
            ).fetchall()
    if not candidates:
        if number:
            return None, f"no encontrada: {set_code} {number}"
        return None, (
            f"falta scryfall_id y no se pudo resolver por set + nombre: {set_code}"
        )
    if len(candidates) == 1:
        return candidates[0]["scryfall_id"], None

    from .catalog import normalize_term

    language = _row_language(row)
    by_lang = [c for c in candidates if normalize_language(c["lang"]) == language]
    pool = by_lang or candidates
    if len(pool) == 1:
        return pool[0]["scryfall_id"], None

    name = normalize_term(row.get("name"))
    if name:
        by_name = [c for c in pool if normalize_term(c["name"]) == name]
        if len(by_name) == 1:
            return by_name[0]["scryfall_id"], None
    return None, (
        f"ambigua: {len(pool)} impresiones para {set_code} {number}; "
        "añade scryfall_id o el nombre exacto"
    )


def _validate_row(
    conn, row: dict, cache: dict | None = None
) -> tuple[int | None, str | None, str | None]:
    """Devuelve (variant_id, error, rechazo).

    `rechazo` es 'rejected_not_ff' cuando la carta existe pero no es Final
    Fantasy. En ese caso no es un error de formato: se omite con su categoría.
    """
    sid, error = _resolve_scryfall_id(conn, row, cache)
    if error:
        return None, error, None

    from . import collection

    if not collection.is_ff_printing(conn, sid):
        exists = conn.execute(
            "SELECT 1 FROM printings WHERE scryfall_id=?", (sid,)
        ).fetchone()
        if exists:
            return None, None, "rejected_not_ff"
        return None, (
            f"no consta en el catálogo FF actual: {sid}; "
            "sincroniza o revisa el catálogo"
        ), None

    raw_finish = (row.get("finish") or "").strip().lower()
    if not raw_finish:
        # Formatos como Moxfield/Deckbox dejan Foil vacío para nonfoil.
        finish = "nonfoil"
    else:
        try:
            finish = normalize_finish(raw_finish)
        except ValueError:
            return None, f"acabado no válido: {row.get('finish') or '(vacío)'}", None
    quantity = _int(row.get("quantity"), 1)
    if quantity <= 0:
        return None, f"cantidad no válida: {row.get('quantity')!r}", None
    language = _row_language(row)
    try:
        variant_id = collection_ops.resolve_variant(conn, sid, finish, language, strict=True)
    except ValueError as exc:
        return None, str(exc), None
    if variant_id is None:
        return None, "no se pudo resolver la variante", None
    return variant_id, None, None


# --------------------------------------------------------------------------
# Coleccion
# --------------------------------------------------------------------------
def export_collection_csv(conn) -> str:
    rows = db.rows_to_dicts(
        conn.execute(
            """SELECT p.scryfall_id, v.finish, v.language, ci.quantity, ci.condition,
                      ci.purchase_price, ci.purchase_currency AS currency, ci.notes
               FROM collection_items ci
               JOIN variants v ON v.id = ci.variant_id
               JOIN printings p ON p.scryfall_id = v.scryfall_id
               WHERE ci.counts_as_owned = 1
               ORDER BY p.name COLLATE NOCASE, p.set_code, p.collector_number_sort, p.collector_number"""
        ).fetchall()
    )
    return _csv_text(rows, COLLECTION_COLUMNS)


def import_collection_csv(conn, text: str, mode: str = "merge") -> dict:
    """Importa coleccion.

    merge   -> anade SOLO lo que no existe (variant_id + condition). Lo que ya
               esta se conserva y se cuenta como duplicado: NO suma cantidades.
    replace -> sustituye la coleccion y restaura exactamente las cantidades.
    """
    if mode not in ("merge", "replace"):
        raise ValueError("mode debe ser 'merge' o 'replace'")
    rows, header_errors = parse_csv_rows(text, required_any={"scryfall_id", "candidate_id", "set_code", "collector_number", "cardmarket_id"})
    stats = {
        "rows": len(rows),
        "imported": 0,
        "units": 0,
        "skipped": 0,
        "duplicates": 0,
        "rejected_not_ff": 0,
        "error_count": len(header_errors),
        "errors": header_errors,
    }
    if header_errors:
        return stats

    now = db.now_iso()
    cache: dict = {}
    with db.transaction(conn):
        if mode == "replace":
            conn.execute("DELETE FROM collection_items")
        for index, row in enumerate(rows, start=2):
            variant_id, error, rejection = _validate_row(conn, row, cache)
            if rejection:
                stats["rejected_not_ff"] = stats.get("rejected_not_ff", 0) + 1
                continue
            if error:
                stats["skipped"] += 1
                _add_error(stats, f"fila {index}: {error}")
                continue
            quantity = max(1, _int(row.get("quantity"), 1))
            try:
                condition = normalize_condition(row.get("condition"))
            except ValueError as exc:
                stats["skipped"] += 1
                _add_error(stats, f"fila {index}: {exc}")
                continue

            if mode == "merge":
                exists = conn.execute(
                    """SELECT id FROM collection_items
                       WHERE variant_id=? AND condition=? AND counts_as_owned=1
                       LIMIT 1""",
                    (variant_id, condition),
                ).fetchone()
                if exists:
                    stats["skipped"] += 1
                    stats["duplicates"] += 1
                    continue

            conn.execute(
                """INSERT INTO collection_items
                       (variant_id, quantity, condition, purchase_price, purchase_currency,
                        notes, manabox_id, misprint, altered, signed, proxy,
                        counts_as_owned, source, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,1,'import',?,?)""",
                (
                    variant_id,
                    quantity,
                    condition,
                    _float(row.get("purchase_price")),
                    (row.get("currency") or "EUR").strip() or "EUR",
                    (row.get("notes") or "").strip() or None,
                    (row.get("manabox_id") or "").strip() or None,
                    1 if _truthy(row.get("misprint")) else 0,
                    1 if _truthy(row.get("altered")) else 0,
                    1 if _truthy(row.get("signed")) else 0,
                    1 if _truthy(row.get("proxy")) else 0,
                    now,
                    now,
                ),
            )
            stats["imported"] += 1
            stats["units"] += quantity
        history.snapshot_value(conn)
    return stats


# --------------------------------------------------------------------------
# Listas
# --------------------------------------------------------------------------
def export_lists_csv(conn) -> str:
    rows = [{"name": item["name"], "description": item["description"]} for item in lists.list_lists(conn)]
    return _csv_text(rows, LIST_COLUMNS)


def export_list_items_csv(conn, list_id: int | None = None) -> str:
    rows: list[dict] = []
    targets = [lists.get_list(conn, list_id)] if list_id else lists.list_lists(conn)
    for target in targets:
        if not target:
            continue
        for item in lists.list_items(conn, int(target["id"])):
            rows.append(
                {
                    "list_name": target["name"],
                    "scryfall_id": item["scryfall_id"],
                    "finish": item["finish"],
                    "language": item["language"],
                    "quantity": item["quantity"],
                    "notes": item["notes"],
                }
            )
    return _csv_text(rows, LIST_ITEM_COLUMNS)


def export_list_csv(conn, list_id: int) -> str:
    return export_list_items_csv(conn, list_id)


def import_list_items_csv(
    conn,
    text: str,
    default_list: str | None = None,
    mode: str = "merge",
    override_list: str | None = None,
) -> dict:
    """Importa elementos de listas.

    merge   -> anade solo (list_id + variant_id) que no existan. No suma.
    replace -> vacia cada lista tocada y restaura las cantidades exactas.

    `override_list` fuerza que TODAS las filas vayan a esa lista, ignorando el
    `list_name` que traiga el CSV. Sin override se mantiene el comportamiento
    anterior (list_name del CSV o `default_list`).
    """
    if mode not in ("merge", "replace"):
        raise ValueError("mode debe ser 'merge' o 'replace'")
    override = (override_list or "").strip() or None
    rows, header_errors = parse_csv_rows(text, required_any={"scryfall_id", "candidate_id", "set_code", "collector_number", "cardmarket_id"})
    stats = {
        "rows": len(rows),
        "imported": 0,
        "units": 0,
        "skipped": 0,
        "duplicates": 0,
        "lists": 0,
        "target_list": override,
        "rejected_not_ff": 0,
        "error_count": len(header_errors),
        "errors": header_errors,
    }
    if header_errors:
        return stats

    now = db.now_iso()
    with db.transaction(conn):
        cleared: set[str] = set()
        for index, row in enumerate(rows, start=2):
            name = (override or row.get("list_name") or default_list or "").strip()
            if not name:
                stats["skipped"] += 1
                _add_error(stats, f"fila {index}: falta list_name")
                continue
            variant_id, error, rejection = _validate_row(conn, row)
            if rejection:
                stats["rejected_not_ff"] = stats.get("rejected_not_ff", 0) + 1
                continue
            if error:
                stats["skipped"] += 1
                _add_error(stats, f"fila {index}: {error}")
                continue
            try:
                target = conn.execute(
                    "SELECT id FROM custom_lists WHERE name = ? COLLATE NOCASE", (name,)
                ).fetchone()
                if target:
                    list_id = int(target["id"])
                else:
                    list_id = int(lists.create_list(conn, name)["id"])
                    stats["lists"] += 1
                if mode == "replace" and name.lower() not in cleared:
                    conn.execute("DELETE FROM custom_list_items WHERE list_id=?", (list_id,))
                    cleared.add(name.lower())
                if mode == "merge":
                    exists = conn.execute(
                        "SELECT id FROM custom_list_items WHERE list_id=? AND variant_id=?",
                        (list_id, variant_id),
                    ).fetchone()
                    if exists:
                        stats["skipped"] += 1
                        stats["duplicates"] += 1
                        continue
                quantity = max(1, _int(row.get("quantity"), 1))
                conn.execute(
                    """INSERT INTO custom_list_items
                           (list_id, variant_id, quantity, notes, created_at, updated_at)
                       VALUES (?,?,?,?,?,?)""",
                    (list_id, variant_id, quantity, (row.get("notes") or "").strip() or None, now, now),
                )
                stats["imported"] += 1
                stats["units"] += quantity
            except Exception as exc:
                stats["skipped"] += 1
                _add_error(stats, f"fila {index}: {exc}")
    return stats


# --------------------------------------------------------------------------
# Ignoradas
# --------------------------------------------------------------------------
def export_ignored_csv(conn) -> str:
    """Ignoradas por grupo + acabado (formato nuevo)."""
    rows: list[dict] = []
    offset = 0
    while True:
        data = groups.list_ignored_groups(conn, limit=500, offset=offset)
        for item in data["items"]:
            for finish in item["finishes"]:
                rows.append(
                    {
                        "group_key": item["group_key"],
                        "finish": finish,
                        "reason": item["reason"],
                    }
                )
        offset += 500
        if offset >= data["total"]:
            break
    return _csv_text(rows, IGNORED_COLUMNS)


def import_ignored_csv(conn, text: str, mode: str = "merge") -> dict:
    """Admite el formato nuevo (group_key+finish) y el antiguo (scryfall_id)."""
    rows, header_errors = parse_csv_rows(text, required_any={"group_key", "scryfall_id", "candidate_id", "set_code", "cardmarket_id"})
    stats = {
        "rows": len(rows),
        "imported": 0,
        "skipped": 0,
        "rejected_not_ff": 0,
        "error_count": len(header_errors),
        "errors": header_errors,
    }
    if header_errors:
        return stats
    with db.transaction(conn):
        if mode == "replace":
            conn.execute("DELETE FROM ignored_groups")
        for index, row in enumerate(rows, start=2):
            try:
                group_key_value = (row.get("group_key") or "").strip()
                finish = (row.get("finish") or "").strip().lower()
                reason = (row.get("reason") or "").strip() or None
                if group_key_value and finish:
                    groups.ignore_group(conn, group_key_value, finish, reason)
                    stats["imported"] += 1
                    continue
                # Formato antiguo: variante concreta.
                variant_id, error, rejection = _validate_row(conn, row)
                if rejection:
                    stats["rejected_not_ff"] = stats.get("rejected_not_ff", 0) + 1
                    continue
                if error:
                    stats["skipped"] += 1
                    _add_error(stats, f"fila {index}: {error}")
                    continue
                groups.ignore_variant(conn, variant_id, reason)
                stats["imported"] += 1
            except Exception as exc:
                stats["skipped"] += 1
                _add_error(stats, f"fila {index}: {exc}")
    return stats


# --------------------------------------------------------------------------
# ZIP completo
# --------------------------------------------------------------------------
def build_metadata(conn) -> dict:
    counts = {
        "collection_items": conn.execute(
            "SELECT COUNT(*) AS n FROM collection_items WHERE counts_as_owned=1"
        ).fetchone()["n"],
        "collection_units": conn.execute(
            "SELECT COALESCE(SUM(quantity),0) AS n FROM collection_items WHERE counts_as_owned=1"
        ).fetchone()["n"],
        "lists": conn.execute("SELECT COUNT(*) AS n FROM custom_lists").fetchone()["n"],
        "list_items": conn.execute("SELECT COUNT(*) AS n FROM custom_list_items").fetchone()["n"],
        "ignored": conn.execute("SELECT COUNT(*) AS n FROM ignored_missing").fetchone()["n"],
        "artcards": conn.execute("SELECT COUNT(*) AS n FROM artcard_review").fetchone()["n"],
    }
    return {
        "app": "ff-mtg",
        "version": __version__,
        "exported_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "counts": counts,
    }


def export_zip(conn) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("coleccion.csv", export_collection_csv(conn))
        zf.writestr("listas.csv", export_lists_csv(conn))
        zf.writestr("lista_elementos.csv", export_list_items_csv(conn))
        zf.writestr("ignoradas.csv", export_ignored_csv(conn))
        zf.writestr("artcards.csv", artcards.export_csv(conn))
        zf.writestr(
            "metadatos.json",
            json.dumps(build_metadata(conn), indent=2, ensure_ascii=False),
        )
    return buffer.getvalue()


def _artcard_key(row: dict) -> tuple[str, str, str, str]:
    """Identidad natural de una art card: set + numero + variante + idioma."""
    return (
        (row.get("set_code") or "").strip().lower(),
        str(row.get("collector_number") or "").strip(),
        (row.get("variant") or "normal").strip().lower(),
        normalize_language(row.get("language") or "en"),
    )


def _truthy(value) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes", "si", "sí")


def import_artcards_csv(conn, text: str, mode: str = "merge") -> dict:
    """Importa artes desde CSV.

    merge   -> idempotente por set + numero + variante + idioma; no duplica.
    replace -> restaura exactamente artcard_review (nunca collection_items).

    Preserva owned, variante, cantidad, notas y demas campos. El formato antiguo
    (`status=confirmed`) se mapea a `owned=1`.
    """
    if mode not in ("merge", "replace"):
        raise ValueError("mode debe ser 'merge' o 'replace'")
    rows, header_errors = parse_csv_rows(text, required_any={"scryfall_id", "candidate_id", "set_code", "collector_number", "cardmarket_id"})
    stats = {
        "rows": len(rows),
        "imported": 0,
        "skipped": 0,
        "duplicates": 0,
        "rejected_not_ff": 0,
        "error_count": len(header_errors),
        "errors": header_errors,
    }
    if header_errors:
        return stats

    with db.transaction(conn):
        if mode == "replace":
            conn.execute("DELETE FROM artcard_review")
        for index, row in enumerate(rows, start=2):
            try:
                key = _artcard_key(row)
                if not key[0] or not key[1]:
                    stats["skipped"] += 1
                    _add_error(stats, f"fila {index}: falta set_code o collector_number")
                    continue
                if mode == "merge":
                    exists = conn.execute(
                        """SELECT id FROM artcard_review
                           WHERE set_code=? AND collector_number=?
                             AND variant=? AND language=?""",
                        key,
                    ).fetchone()
                    if exists:
                        stats["duplicates"] += 1
                        stats["skipped"] += 1
                        continue
                status = (row.get("status") or "pending").strip().lower()
                if status not in artcards.STATUSES:
                    status = "pending"
                owned = _truthy(row.get("owned")) or status == "confirmed"
                artcards.create_artcard(
                    conn,
                    status=status,
                    owned=owned,
                    name=row.get("name"),
                    set_code=row.get("set_code"),
                    collector_number=row.get("collector_number"),
                    variant=row.get("variant") or "normal",
                    scryfall_id=(row.get("scryfall_id") or "").strip() or None,
                    language=row.get("language"),
                    quantity=_int(row.get("quantity"), 1) or 1,
                    signed_gold=_truthy(row.get("signed_gold")),
                    paired_playable=row.get("paired_playable"),
                    notes=row.get("notes"),
                    source=row.get("source") or "import:csv",
                )
                stats["imported"] += 1
            except Exception as exc:
                stats["skipped"] += 1
                _add_error(stats, f"fila {index}: {exc}")
    return stats


def import_zip(conn, data: bytes, mode: str = "merge") -> dict:
    """Importa una copia completa. Valida antes de tocar nada."""
    if mode not in ("merge", "replace"):
        raise ValueError("mode debe ser 'merge' o 'replace'")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("El archivo no es un ZIP válido") from exc

    names = set(zf.namelist())
    if "coleccion.csv" not in names:
        raise ValueError("El ZIP no contiene coleccion.csv")

    def read(name: str) -> str:
        return zf.read(name).decode("utf-8-sig") if name in names else ""

    metadata = {}
    if "metadatos.json" in names:
        try:
            metadata = json.loads(read("metadatos.json"))
        except json.JSONDecodeError:
            metadata = {}

    result = {
        "mode": mode,
        "metadata": metadata,
        "collection": import_collection_csv(conn, read("coleccion.csv"), mode=mode),
        "lists": {"rows": 0, "imported": 0, "errors": []},
        "list_items": {"rows": 0, "imported": 0, "errors": []},
        "ignored": {"rows": 0, "imported": 0, "errors": []},
        "artcards": {"rows": 0, "imported": 0, "errors": []},
    }

    if "listas.csv" in names:
        rows, header_errors = parse_csv_rows(read("listas.csv"), required_any={"name"})
        result["lists"]["rows"] = len(rows)
        result["lists"]["errors"] = header_errors
        with db.transaction(conn):
            if mode == "replace":
                conn.execute("DELETE FROM custom_lists")
            for row in rows:
                name = (row.get("name") or "").strip()
                if not name:
                    continue
                try:
                    lists.create_list(conn, name, (row.get("description") or "").strip() or None)
                    result["lists"]["imported"] += 1
                except ValueError:
                    continue  # ya existe: no es un error en merge

    if "lista_elementos.csv" in names:
        result["list_items"] = import_list_items_csv(conn, read("lista_elementos.csv"), mode=mode)

    if "ignoradas.csv" in names:
        result["ignored"] = import_ignored_csv(conn, read("ignoradas.csv"), mode=mode)

    if "artcards.csv" in names:
        result["artcards"] = import_artcards_csv(conn, read("artcards.csv"), mode=mode)
    return result
