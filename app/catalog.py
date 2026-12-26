# SPDX-License-Identifier: MIT
"""Sincronizacion del catalogo de cartas Final Fantasy.

Fuentes de inclusion (todas auditables en la tabla catalog_inclusion):

  1. **Sets directos** de Scryfall: FIN, FIC, FCA, PFIN, RFIN, PSS5, TFIN,
     TFIC, WFIN, AFIN, AFIC (semilla en config/catalog_sets.json).
  2. **Grupos de sets**: `(g:fin or g:fic) lang:any game:paper`, fuente
     complementaria (no garantia total).
  3. **promo_types** con prefijo `ff` (ffx, ffvii, ffviii, ffix, ffxiv, ffxv,
     ffxvi, sldbonus...) en sets genericos tipo SLD/PMEI/SCH.
  4. **Coincidencia de flavor_name o nombre** con el catalogo FF, cuando
     promo_types no basta. Estas NO se incluyen solas: se guardan como
     candidatas en `catalog_candidate` para que el usuario las cure.
  5. **Inclusiones manuales** del usuario (scope='card').

Todas las busquedas usan `include_extras`, `include_multilingual` e
`include_variations` (ver app/scryfall.py) para no perder tokens, emblemas,
memorabilia, variantes raras ni idiomas.

Las art cards (layout art_series o set_type memorabilia, p.ej. AFIN/AFIC) se
guardan como impresiones pero quedan FUERA del calculo de faltantes.
"""

from __future__ import annotations

import json
import re
import unicodedata

from . import backup, config, db
from .variants import finishes_from_scryfall, normalize_language, price_for_finish

#: Sets que se vigilan aunque no esten incluidos: pueden contener cartas FF.
WATCHED_GENERIC_SETS = ("sld", "pmei", "sch", "slp", "slc", "sldb")

#: Prefijos de promo_types que marcan una carta como Final Fantasy.
FF_PROMO_PREFIX = "ff"

#: Prioridad del origen de inclusion (mayor gana al fusionar).
SOURCE_PRIORITY = {
    "curated": 7,
    "bulk": 6,
    "set": 5,
    "group": 4,
    "promo_types": 3,
    "name_match": 2,
    "manual": 1,
    "collection": 0,
}

#: Nombres demasiado genericos para usarlos como pista de pertenencia FF.
GENERIC_NAMES = {
    "hero", "heroes", "bird", "birds", "treasure", "food", "clue", "copy",
    "elemental", "knight", "wizard", "warrior", "soldier", "zombie", "goblin",
    "elf", "dwarf", "beast", "angel", "demon", "dragon", "spirit", "token",
    "thopter", "servo", "construct", "plant", "saproling", "cat", "dog",
    "horror", "robot warrior", "darkstar", "moogle", "frog", "chocobo",
}


# --------------------------------------------------------------------------
# Semilla de inclusion
# --------------------------------------------------------------------------
def load_seed() -> dict:
    if not config.CATALOG_SETS_FILE.exists():
        return {"sets": [], "groups": [], "notes": ""}
    return json.loads(config.CATALOG_SETS_FILE.read_text(encoding="utf-8"))


def seed_inclusion(conn) -> int:
    """Inserta la semilla sin pisar decisiones ya tomadas por el usuario."""
    seed = load_seed()
    inserted = 0
    for entry in seed.get("sets", []):
        cur = conn.execute(
            """INSERT INTO catalog_inclusion
                   (scope, set_code, status, reason, source, auto, decided_by, decided_at)
               VALUES ('set', ?, ?, ?, ?, 1, 'seed', ?)
               ON CONFLICT DO NOTHING""",
            (
                entry["code"],
                entry.get("status", "pending"),
                entry.get("reason", ""),
                entry.get("source", "config/catalog_sets.json"),
                db.now_iso(),
            ),
        )
        inserted += cur.rowcount or 0
    return inserted


def included_sets(conn) -> list[str]:
    rows = conn.execute(
        "SELECT set_code FROM catalog_inclusion WHERE scope='set' AND status='included'"
    ).fetchall()
    return [r["set_code"] for r in rows]


def pending_sets(conn) -> list[str]:
    rows = conn.execute(
        "SELECT set_code FROM catalog_inclusion WHERE scope='set' AND status='pending'"
    ).fetchall()
    return [r["set_code"] for r in rows]


def included_card_ids(conn) -> list[str]:
    rows = conn.execute(
        "SELECT scryfall_id FROM catalog_inclusion "
        "WHERE scope='card' AND status='included' AND scryfall_id IS NOT NULL"
    ).fetchall()
    return [r["scryfall_id"] for r in rows]


def record_card_inclusion(
    conn,
    scryfall_id: str,
    status: str,
    reason: str,
    source: str,
    auto: bool = True,
    decided_by: str = "sync",
) -> None:
    """Registra (o actualiza si es automatica) la inclusion de una carta suelta."""
    row = conn.execute(
        "SELECT id, auto FROM catalog_inclusion WHERE scope='card' AND scryfall_id=?",
        (scryfall_id,),
    ).fetchone()
    if row:
        if row["auto"]:
            conn.execute(
                "UPDATE catalog_inclusion SET status=?, reason=?, source=?, decided_at=? "
                "WHERE id=?",
                (status, reason, source, db.now_iso(), row["id"]),
            )
        return
    conn.execute(
        """INSERT INTO catalog_inclusion
               (scope, scryfall_id, status, reason, source, auto, decided_by, decided_at)
           VALUES ('card', ?, ?, ?, ?, ?, ?, ?)""",
        (
            scryfall_id,
            status,
            reason,
            source,
            1 if auto else 0,
            decided_by,
            db.now_iso(),
        ),
    )


# --------------------------------------------------------------------------
# Clasificacion de cartas
# --------------------------------------------------------------------------
def ff_promo_types(card: dict) -> list[str]:
    """promo_types con prefijo 'ff' (ffx, ffvii, ffix, ffxiv...)."""
    out = []
    for item in card.get("promo_types") or []:
        text = str(item).lower()
        if text.startswith(FF_PROMO_PREFIX) and len(text) >= 3:
            out.append(text)
    return out


def is_art_card(card: dict) -> bool:
    """Art card = layout art_series o set de tipo memorabilia (AFIN/AFIC).

    OJO: FCA (Through the Ages) es set_type 'masterpiece' y son cartas USABLES,
    no art cards. Por eso no se usa 'promo' ni 'secret lair' como criterio.
    """
    if (card.get("layout") or "") == "art_series":
        return True
    return (card.get("set_type") or "") == "memorabilia"


def classify(card: dict, included: set[str], pending: set[str]) -> tuple[str, str, str]:
    """Devuelve (status, reason, source) para una carta fuera de los sets incluidos.

    status: 'included' | 'pending' | 'excluded'
    """
    set_code = (card.get("set") or "").lower()
    if set_code in included:
        return "included", f"set incluido: {set_code}", "scryfall:set"
    if set_code in pending:
        ff_types = ff_promo_types(card)
        if ff_types:
            return (
                "included",
                f"set pendiente ({set_code}) pero promo_types Final Fantasy: {','.join(ff_types)}",
                "scryfall:promo_types",
            )
        return (
            "pending",
            f"set pendiente de curaduria: {set_code}",
            "scryfall:set",
        )
    ff_types = ff_promo_types(card)
    if ff_types:
        return (
            "included",
            f"promo_types Final Fantasy en set generico {set_code}: {','.join(ff_types)}",
            "scryfall:promo_types",
        )
    return "excluded", f"sin relacion Final Fantasy identificada ({set_code})", "scryfall:set"


# --------------------------------------------------------------------------
# Pistas por nombre / flavor_name (candidatas, NO inclusion automatica)
# --------------------------------------------------------------------------
def normalize_term(value: str | None) -> str:
    """Normaliza un nombre para comparar: minusculas, sin tildes ni puntuacion."""
    if not value:
        return ""
    text = str(value).split("//")[0]
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower()
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _is_distinctive(term: str) -> bool:
    if not term or term in GENERIC_NAMES:
        return False
    words = term.split()
    return len(words) >= 2 or len(term) >= 10


def build_ff_terms(conn) -> tuple[set[str], set[str]]:
    """Devuelve (flavor_terms, name_terms) del catalogo FF ya incluido.

    flavor_terms es la senal fuerte (los drops de Secret Lair FF usan
    flavor_name con el nombre del hechizo/personaje original).
    name_terms se filtra para evitar nombres genericos de tokens.
    """
    rows = conn.execute(
        """SELECT p.name, p.raw_json, p.is_token, p.is_emblem
           FROM printings p
           WHERE p.is_stub = 0
             AND p.is_art_series = 0
             AND (
                 p.set_code IN (
                     SELECT set_code FROM catalog_inclusion
                     WHERE scope='set' AND status='included'
                 )
                 OR p.scryfall_id IN (
                     SELECT scryfall_id FROM catalog_inclusion
                     WHERE scope='card' AND status='included'
                 )
             )"""
    ).fetchall()
    flavor_terms: set[str] = set()
    name_terms: set[str] = set()
    for row in rows:
        if not row["is_token"] and not row["is_emblem"]:
            term = normalize_term(row["name"])
            if _is_distinctive(term):
                name_terms.add(term)
        try:
            raw = json.loads(row["raw_json"] or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        flavor = raw.get("flavor_name")
        if flavor:
            term = normalize_term(flavor)
            if len(term) >= 4:
                flavor_terms.add(term)
    return flavor_terms, name_terms


def candidate_hint(
    card: dict, flavor_terms: set[str], name_terms: set[str]
) -> tuple[str, str] | None:
    """Devuelve (reason, source) si la carta parece FF por nombre/flavor_name."""
    flavor = card.get("flavor_name")
    flavor_term = normalize_term(flavor)
    if flavor_term and flavor_term in flavor_terms:
        return (
            f"flavor_name '{flavor}' coincide con el catalogo FF",
            "scryfall:flavor_name",
        )
    if card.get("is_token") or (card.get("layout") in ("token", "double_faced_token", "emblem")):
        return None
    name_term = normalize_term(card.get("name"))
    if name_term and name_term in name_terms:
        return (
            f"nombre '{card.get('name')}' coincide con una carta FF del catalogo",
            "scryfall:name_match",
        )
    return None


def register_candidate(conn, card: dict, reason: str, source: str) -> bool:
    """Guarda una candidata a curar sin meterla en `printings`."""
    cur = conn.execute(
        """INSERT INTO catalog_candidate
               (scryfall_id, set_code, name, flavor_name, collector_number, lang,
                reason, source, status, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,'pending',?,?)
           ON CONFLICT(scryfall_id) DO NOTHING""",
        (
            card["id"],
            (card.get("set") or "").lower(),
            card.get("name"),
            card.get("flavor_name"),
            card.get("collector_number"),
            normalize_language(card.get("lang")),
            reason,
            source,
            db.now_iso(),
            db.now_iso(),
        ),
    )
    return bool(cur.rowcount)


def list_candidates(conn, status: str = "pending", limit: int = 500) -> list[dict]:
    clauses, params = [], {"limit": limit}
    if status and status != "all":
        clauses.append("status = :status")
        params["status"] = status
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = conn.execute(
        f"""SELECT * FROM catalog_candidate{where}
            ORDER BY set_code, CAST(collector_number AS INTEGER), name
            LIMIT :limit""",
        params,
    ).fetchall()
    return db.rows_to_dicts(rows)


def promote_candidate(conn, candidate_id: int, client=None) -> dict | None:
    """Incluye una candidata en el catalogo (y la marca como promovida)."""
    row = conn.execute(
        "SELECT * FROM catalog_candidate WHERE id = ?", (candidate_id,)
    ).fetchone()
    if not row:
        return None
    if client is not None:
        card = client.card(row["scryfall_id"])
        upsert_printing(conn, card, inclusion_source="manual")
    record_card_inclusion(
        conn,
        row["scryfall_id"],
        "included",
        f"promovida desde candidatas: {row['reason']}",
        "usuario",
        auto=False,
        decided_by="usuario",
    )
    conn.execute(
        "UPDATE catalog_candidate SET status='promoted', updated_at=? WHERE id=?",
        (db.now_iso(), candidate_id),
    )
    return dict(row)


def dismiss_candidate(conn, candidate_id: int) -> bool:
    cur = conn.execute(
        "UPDATE catalog_candidate SET status='dismissed', updated_at=? WHERE id=?",
        (db.now_iso(), candidate_id),
    )
    return bool(cur.rowcount)


# --------------------------------------------------------------------------
# Upsert de impresiones y variantes
# --------------------------------------------------------------------------
def _collector_sort(number: str | None) -> int | None:
    if not number:
        return None
    match = re.match(r"(\d+)", str(number))
    return int(match.group(1)) if match else None


def _image_uris(card: dict) -> dict:
    uris = card.get("image_uris") or {}
    if not uris:
        for face in card.get("card_faces") or []:
            if face.get("image_uris"):
                uris = face["image_uris"]
                break
    return uris


def _set_inclusion_source(conn, scryfall_id: str, source: str) -> None:
    """Guarda el origen de inclusion conservando el de mayor prioridad."""
    if not source:
        return
    cases = " ".join(
        f"WHEN '{key}' THEN {value}" for key, value in SOURCE_PRIORITY.items()
    )
    conn.execute(
        f"""UPDATE printings SET inclusion_source = :new
            WHERE scryfall_id = :sid
              AND (inclusion_source IS NULL
                   OR (CASE inclusion_source {cases} ELSE 0 END)
                      < (CASE :new {cases} ELSE 0 END))""",
        {"new": source, "sid": scryfall_id},
    )


def upsert_printing(conn, card: dict, source: str = "scryfall", inclusion_source: str | None = None) -> str:
    """Inserta/actualiza una impresion a partir del JSON de Scryfall."""
    sid = card.get("id")
    if not sid:
        raise ValueError("La carta de Scryfall no trae 'id'")
    images = _image_uris(card)
    layout = card.get("layout") or ""
    set_type = card.get("set_type") or ""
    is_token = (
        1
        if layout in ("token", "double_faced_token")
        or (set_type == "token" and layout != "emblem")
        else 0
    )
    is_emblem = 1 if layout == "emblem" else 0
    now = db.now_iso()
    values = {
        "scryfall_id": sid,
        "oracle_id": card.get("oracle_id"),
        "name": card.get("name") or "",
        "set_code": (card.get("set") or "").lower(),
        "set_name": card.get("set_name"),
        "set_type": set_type,
        "collector_number": card.get("collector_number"),
        "collector_number_sort": _collector_sort(card.get("collector_number")),
        "rarity": card.get("rarity"),
        "layout": layout,
        "lang": normalize_language(card.get("lang")),
        "finishes": json.dumps(finishes_from_scryfall(card)),
        "type_line": card.get("type_line"),
        "oracle_text": card.get("oracle_text"),
        "printed_name": card.get("printed_name"),
        "mana_cost": card.get("mana_cost"),
        "cmc": card.get("cmc"),
        "colors": json.dumps(card.get("colors") or []),
        "color_identity": json.dumps(card.get("color_identity") or []),
        "promo": 1 if card.get("promo") else 0,
        "promo_types": json.dumps(card.get("promo_types") or []),
        "digital": 1 if card.get("digital") else 0,
        "oversized": 1 if card.get("oversized") else 0,
        "full_art": 1 if card.get("full_art") else 0,
        "textless": 1 if card.get("textless") else 0,
        "is_token": is_token,
        "is_emblem": is_emblem,
        "is_art_series": 1 if is_art_card(card) else 0,
        "image_small": images.get("small"),
        "image_normal": images.get("normal"),
        "image_large": images.get("large"),
        "image_png": images.get("png"),
        "scryfall_uri": card.get("scryfall_uri"),
        "released_at": card.get("released_at"),
        "is_stub": 0,
        "source": source,
        "inclusion_source": inclusion_source,
        "raw_json": json.dumps(card, ensure_ascii=False),
        "fetched_at": now,
        "created_at": now,
        "updated_at": now,
    }
    columns = ", ".join(values)
    placeholders = ", ".join(f":{k}" for k in values)
    updates = ", ".join(
        f"{k} = excluded.{k}" for k in values if k not in ("scryfall_id", "inclusion_source")
    )
    conn.execute(
        f"INSERT INTO printings ({columns}) VALUES ({placeholders}) "
        f"ON CONFLICT(scryfall_id) DO UPDATE SET {updates}",
        values,
    )
    _set_inclusion_source(conn, sid, inclusion_source)
    ensure_variants(conn, sid, values["finishes"], values["lang"])
    apply_prices(conn, sid, card.get("prices") or {})
    return sid


def ensure_variants(conn, scryfall_id: str, finishes_json: str | list, language: str) -> list[int]:
    """Crea las variantes (acabado x idioma) que falten. Devuelve sus ids."""
    finishes = json.loads(finishes_json) if isinstance(finishes_json, str) else finishes_json
    lang = normalize_language(language)
    ids = []
    for finish in finishes or ["nonfoil"]:
        conn.execute(
            """INSERT INTO variants (scryfall_id, finish, language, created_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(scryfall_id, finish, language) DO NOTHING""",
            (scryfall_id, finish, lang, db.now_iso()),
        )
        row = conn.execute(
            "SELECT id FROM variants WHERE scryfall_id=? AND finish=? AND language=?",
            (scryfall_id, finish, lang),
        ).fetchone()
        if row:
            ids.append(int(row["id"]))
    return ids


def apply_prices(conn, scryfall_id: str, prices: dict, synced_at: str | None = None) -> int:
    """Vuelca prices.eur / eur_foil / eur_etched a cada variante del acabado.

    Si el precio no existe se guarda NULL (la UI muestra N/D). No se inventan
    precios ni se convierten divisas.
    """
    stamp = synced_at or db.now_iso()
    updated = 0
    rows = conn.execute(
        "SELECT id, finish, price_source FROM variants WHERE scryfall_id = ?",
        (scryfall_id,),
    ).fetchall()
    for row in rows:
        # Las variantes de los datos de prueba conservan su precio inventado:
        # asi la grafica de ejemplo sigue cuadrando aunque se sincronicen precios.
        if row["price_source"] == "demo":
            continue
        price = price_for_finish(prices, row["finish"])
        conn.execute(
            "UPDATE variants SET price_eur=?, price_currency='EUR', "
            "price_source='scryfall:cardmarket', price_synced_at=? WHERE id=?",
            (price, stamp, row["id"]),
        )
        updated += 1
    return updated


def upsert_set(conn, data: dict) -> None:
    """Cache de /sets. OJO: no marca synced_at (eso solo lo hace el sync real)."""
    conn.execute(
        """INSERT INTO sets (code, name, set_type, released_at, card_count, digital,
                            icon_svg_uri, parent_set_code, scryfall_set_id, synced_at)
           VALUES (?,?,?,?,?,?,?,?,?,NULL)
           ON CONFLICT(code) DO UPDATE SET
             name=excluded.name, set_type=excluded.set_type,
             released_at=excluded.released_at, card_count=excluded.card_count,
             digital=excluded.digital, icon_svg_uri=excluded.icon_svg_uri,
             parent_set_code=excluded.parent_set_code,
             scryfall_set_id=excluded.scryfall_set_id""",
        (
            (data.get("code") or "").lower(),
            data.get("name") or "",
            data.get("set_type"),
            data.get("released_at"),
            data.get("card_count"),
            1 if data.get("digital") else 0,
            data.get("icon_svg_uri"),
            data.get("parent_set_code"),
            data.get("id"),
        ),
    )


# --------------------------------------------------------------------------
# Sincronizacion
# --------------------------------------------------------------------------
def sync_catalog(
    conn,
    client,
    set_codes: list[str] | None = None,
    limit_per_set: int | None = None,
    include_groups: bool = True,
    include_watched: bool = True,
    progress=None,
    make_backup: bool = True,
) -> dict:
    """Sincroniza el catalogo. Devuelve un resumen con contadores."""
    seed_inclusion(conn)
    backup_path = backup.backup_before_write("catalog", conn=conn) if make_backup else None
    log_id = db.log_start(conn, "catalog", "Sincronizando catálogo")
    stats = {
        "sets": 0,
        "cards": 0,
        "included_by_promo": 0,
        "candidates": 0,
        "art_cards": 0,
        "tokens": 0,
        "emblems": 0,
        "group_totals": {},
        "backup": str(backup_path) if backup_path else None,
        "errors": [],
    }

    try:
        for data in client.sets():
            upsert_set(conn, data)
    except Exception as exc:  # sin red seguimos con lo que haya en BD
        stats["errors"].append(f"/sets: {exc}")

    included = set(included_sets(conn))
    pending = set(pending_sets(conn))
    targets = [s.lower() for s in (set_codes or sorted(included))]

    def _emit(msg: str) -> None:
        if progress:
            progress(msg, stats)

    for code in targets:
        _emit(f"Sincronizando set {code}...")
        count = 0
        try:
            for card in client.search(f"set:{code}"):
                upsert_printing(conn, card, inclusion_source="set")
                count += 1
                stats["cards"] += 1
                if card.get("layout") == "art_series":
                    stats["art_cards"] += 1
                elif card.get("layout") in ("token", "double_faced_token"):
                    stats["tokens"] += 1
                elif card.get("layout") == "emblem":
                    stats["emblems"] += 1
                if limit_per_set and count >= limit_per_set:
                    break
        except Exception as exc:
            stats["errors"].append(f"set {code}: {exc}")
        conn.execute(
            "UPDATE sets SET synced_at=? WHERE code=?", (db.now_iso(), code)
        )
        stats["sets"] += 1

    # Fuente complementaria: grupos de sets (g:fin or g:fic).
    if include_groups and not set_codes:
        seed = load_seed()
        for group in seed.get("groups", []):
            query = group.get("query")
            if not query:
                continue
            _emit(f"Consultando grupo: {query}")
            count = 0
            total_box: dict = {}

            def _on_page(pages, size, total, _box=total_box):
                if total is not None:
                    _box["total"] = total

            try:
                for card in client.search(query, page_cb=_on_page):
                    upsert_printing(conn, card, inclusion_source="group")
                    count += 1
                    stats["cards"] += 1
                    if limit_per_set and count >= limit_per_set:
                        break
                if "total" in total_box:
                    stats["group_totals"][query] = total_box["total"]
                    db.set_meta(conn, f"group_count:{query}", str(total_box["total"]))
            except Exception as exc:
                stats["errors"].append(f"grupo {query}: {exc}")

    # Descubrimiento en sets genericos: promo_types + pistas por nombre.
    if include_watched and not set_codes:
        flavor_terms, name_terms = build_ff_terms(conn)
        for code in WATCHED_GENERIC_SETS:
            if code in included:
                continue
            _emit(f"Buscando cartas FF en set generico {code}...")
            count = 0
            try:
                for card in client.search(f"set:{code}"):
                    status, reason, source = classify(card, included, pending)
                    if status == "included":
                        upsert_printing(conn, card, inclusion_source="promo_types")
                        record_card_inclusion(
                            conn, card["id"], "included", reason, source, auto=True
                        )
                        stats["included_by_promo"] += 1
                        stats["cards"] += 1
                    else:
                        hint = candidate_hint(card, flavor_terms, name_terms)
                        if hint:
                            if register_candidate(conn, card, hint[0], hint[1]):
                                stats["candidates"] += 1
                    count += 1
                    if limit_per_set and count >= limit_per_set:
                        break
            except Exception as exc:
                stats["errors"].append(f"vigilado {code}: {exc}")

    # Inclusiones manuales por carta.
    for sid in included_card_ids(conn):
        exists = conn.execute(
            "SELECT 1 FROM printings WHERE scryfall_id=?", (sid,)
        ).fetchone()
        if exists:
            continue
        try:
            upsert_printing(conn, client.card(sid), inclusion_source="manual")
            stats["cards"] += 1
        except Exception as exc:
            stats["errors"].append(f"carta {sid}: {exc}")

    # Impresiones provisionales que el usuario posee: se resuelven siempre.
    try:
        stats["collection_resolution"] = resolve_collection_stubs(conn, client)
        if stats["collection_resolution"]["missing"]:
            stats["errors"].extend(
                f"coleccion: {m}" for m in stats["collection_resolution"]["missing"]
            )
    except Exception as exc:
        stats["errors"].append(f"resolve_collection: {exc}")

    # Catalogo auxiliar de art cards (incluye gold_stamped).
    try:
        stats["artcard_catalog"] = sync_artcard_catalog(conn)
    except Exception as exc:
        stats["artcard_catalog"] = 0
        stats["errors"].append(f"artcard_catalog: {exc}")

    db.set_meta(conn, "catalog_last_sync", db.now_iso())
    db.log_finish(
        conn,
        log_id,
        "ok" if not stats["errors"] else "partial",
        f"{stats['cards']} cartas en {stats['sets']} sets",
        stats,
    )
    return stats


#: Sets pequenos de promos FF que se validan contra la API (no contra el bulk).
SMALL_FF_SETS = ("pf25", "ppro", "pspl", "pw25")


def review_sets_via_api(conn, client, set_codes: tuple[str, ...] = SMALL_FF_SETS, progress=None) -> dict:
    """Valida sets pequenos con /cards/search (extras + multilingual + variations).

    El bulk puede ir por detras de la API o no incluir alguna variante de idioma.
    Aqui se compara la respuesta real de la API con la BD y se completa lo que
    falte: impresiones y acabados.
    """
    stats = {"sets": {}, "missing": 0, "inserted": 0, "variants_added": 0, "errors": []}
    for code in set_codes:
        found = 0
        missing = 0
        inserted = 0
        variants_added = 0
        if progress:
            progress(f"Revisando set {code} contra la API...", stats)
        try:
            for card in client.search(f"set:{code}"):
                found += 1
                sid = card.get("id")
                if not sid:
                    continue
                ff_types = ff_promo_types(card)
                row = conn.execute(
                    "SELECT finishes FROM printings WHERE scryfall_id=?", (sid,)
                ).fetchone()
                if row is None:
                    if not ff_types:
                        continue
                    missing += 1
                    upsert_printing(conn, card, inclusion_source="api_review")
                    record_card_inclusion(
                        conn,
                        sid,
                        "included",
                        f"revision API set {code}: promo_types FF {','.join(ff_types)}",
                        "scryfall:api_review",
                        auto=False,
                        decided_by="api_review",
                    )
                    inserted += 1
                else:
                    want = set(finishes_from_scryfall(card))
                    have = {
                        r["finish"]
                        for r in conn.execute(
                            "SELECT finish FROM variants WHERE scryfall_id=?", (sid,)
                        )
                    }
                    diff = sorted(want - have)
                    if diff:
                        ensure_variants(conn, sid, diff, card.get("lang") or "en")
                        variants_added += len(diff)
        except Exception as exc:
            stats["errors"].append(f"set {code}: {exc}")
        stats["sets"][code] = {
            "found": found,
            "missing": missing,
            "inserted": inserted,
            "variants_added": variants_added,
        }
        stats["missing"] += missing
        stats["inserted"] += inserted
        stats["variants_added"] += variants_added
    db.set_meta(conn, "api_review_at", db.now_iso())
    db.set_meta(conn, "api_review_sets", ",".join(set_codes))
    db.set_meta(conn, "api_review_missing", str(stats["missing"]))
    return stats


def resolve_collection_stubs(conn, client, progress=None) -> dict:
    """Resuelve contra Scryfall las impresiones provisionales que el usuario posee.

    Un ID del CSV puede no haberse resuelto por dos motivos:
      * su set no esta incluido y la carta no lleva `promo_types` ff (caso real:
        Sazh's Chocobo PMEI 2026-17, promo_types ['resale','mediainsert',
        'universesbeyond']);
      * el sincronizador no la ha visto.

    Como es una carta que el usuario TIENE, se enriquece siempre y se incluye en
    el catalogo con motivo explicito. No se inventan datos: si Scryfall no la
    conoce, se queda como provisional y se reporta.
    """
    rows = conn.execute(
        """SELECT DISTINCT p.scryfall_id, p.name, p.set_code
           FROM printings p
           WHERE p.is_stub = 1
             AND p.scryfall_id IN (
                 SELECT v.scryfall_id FROM variants v
                 JOIN collection_items ci ON ci.variant_id = v.id
             )
           ORDER BY p.set_code, p.name"""
    ).fetchall()
    included = set(included_sets(conn))
    resolved = 0
    missing: list[str] = []
    for row in rows:
        if progress:
            progress(f"Resolviendo {row['name']}...", {})
        try:
            card = client.card(row["scryfall_id"])
        except Exception as exc:
            missing.append(f"{row['name']} ({row['set_code']}): {exc}")
            continue
        upsert_printing(conn, card, inclusion_source="collection")
        if (card.get("set") or "").lower() not in included:
            record_card_inclusion(
                conn,
                row["scryfall_id"],
                "included",
                "presente en la coleccion del usuario (CSV ManaBox)",
                "manabox_csv",
                auto=False,
                decided_by="collection",
            )
        conn.execute(
            "UPDATE catalog_candidate SET status='promoted', updated_at=? "
            "WHERE scryfall_id=? AND status='pending'",
            (db.now_iso(), row["scryfall_id"]),
        )
        resolved += 1
    return {"stubs": len(rows), "resolved": resolved, "missing": missing}


def sync_artcard_catalog(conn) -> int:
    """Rellena artcard_catalog desde AFIN/AFIC ya sincronizados.

    AFIN existe en version normal y gold-stamped; Scryfall solo expone la
    normal, asi que la gold_stamped se crea como fila auxiliar sin Scryfall ID.
    AFIC (Scene Box) no tiene gold-stamped.
    """
    added = 0
    rows = conn.execute(
        "SELECT scryfall_id, set_code, collector_number, name, image_normal "
        "FROM printings WHERE is_art_series=1 AND set_code IN ('afin','afic')"
    ).fetchall()
    for row in rows:
        variants = ["normal"]
        if row["set_code"] == "afin":
            variants.append("gold_stamped")
        for variant in variants:
            cur = conn.execute(
                """INSERT INTO artcard_catalog
                       (set_code, collector_number, name, variant, scryfall_id,
                        image_normal, source, notes, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(set_code, collector_number, variant) DO NOTHING""",
                (
                    row["set_code"],
                    row["collector_number"],
                    row["name"],
                    variant,
                    row["scryfall_id"] if variant == "normal" else None,
                    row["image_normal"],
                    "scryfall:art_series",
                    (
                        "Gold-stamped: existe fisicamente pero Scryfall no la expone "
                        "como variante con ID propio"
                        if variant == "gold_stamped"
                        else None
                    ),
                    db.now_iso(),
                ),
            )
            added += cur.rowcount or 0
    # Deja las art cards disponibles en la lista de revision (idempotente).
    # Las imagenes sin firma de CardTrader se traen aparte (sync/CLI), no aqui:
    # esta funcion tambien se usa en tests sin red.
    try:
        from . import artcards

        artcards.resolve_catalog_images(conn)
        artcards.populate_review_from_catalog(conn)
    except Exception:
        pass
    return added
