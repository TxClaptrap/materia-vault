# SPDX-License-Identifier: MIT
"""Revision de ART CARDS (lista aparte, nunca propiedad automatica).

Reglas del proyecto:
  * Una art card NO se marca como poseida ni descuenta faltantes hasta que el
    usuario la confirma expresamente.
  * AFIN (Final Fantasy Art Series) existe en version normal y gold-stamped.
    Scryfall solo expone la normal, asi que la gold-stamped se registra a mano
    (variant='gold_stamped', sin Scryfall ID propio).
  * AFIC (Scene Box) no tiene gold-stamped; sus cartas usables (FIC 444-462)
    siguen en el catalogo principal.
  * El campo Signed del CSV de ManaBox NO implica firma dorada: en el CSV
    actual todos los Signed son false. Por eso signed_gold es un campo aparte.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re

from . import activity, db

STATUSES = ("pending", "confirmed", "discarded")
VARIANTS = ("normal", "gold_stamped")

EXPORT_COLUMNS = [
    "id",
    "status",
    "owned",
    "name",
    "set_code",
    "collector_number",
    "variant",
    "scryfall_id",
    "language",
    "quantity",
    "signed_gold",
    "paired_playable",
    "notes",
    "source",
    "created_at",
    "updated_at",
]


#: Scryfall ID con el que se resuelve el precio de una art card:
#:   1) el suyo propio (artes normales, que si existen en Scryfall);
#:   2) la normal del catalogo auxiliar (gold_stamped comparte precio con la normal);
#:   3) cualquier impresion art_series del mismo set + numero.
_ART_PRICE_SID_SQL = """
    COALESCE(
        ar.scryfall_id,
        (SELECT ac.scryfall_id FROM artcard_catalog ac
          WHERE ac.set_code = ar.set_code AND ac.collector_number = ar.collector_number
            AND ac.variant = 'normal' AND ac.scryfall_id IS NOT NULL LIMIT 1),
        (SELECT p2.scryfall_id FROM printings p2
          WHERE p2.set_code = ar.set_code AND p2.collector_number = ar.collector_number
            AND p2.is_art_series = 1 LIMIT 1)
    )
"""

#: Alias publico del fragmento SQL de resolucion de precio (lo reutiliza groups).
ART_PRICE_SID_SQL = _ART_PRICE_SID_SQL

_PRICE_OUTER_SQL = """
    SELECT r.*,
           (SELECT MIN(v.price_eur) FROM variants v
             WHERE v.scryfall_id = r.price_scryfall_id) AS price_eur
    FROM (
        SELECT ar.*, {sid_sql} AS price_scryfall_id
        FROM artcard_review ar
        {where}
    ) r
"""


def list_artcards(conn, status: str | None = None, q: str | None = None, owned: bool | None = None) -> list[dict]:
    clauses, params = [], {}
    if owned is not None:
        clauses.append("owned = :owned")
        params["owned"] = 1 if owned else 0
    elif status and status != "all":
        clauses.append("status = :status")
        params["status"] = status
    if q:
        clauses.append("(name LIKE :q OR notes LIKE :q)")
        params["q"] = f"%{q}%"
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = _PRICE_OUTER_SQL.format(sid_sql=_ART_PRICE_SID_SQL, where=where)
    rows = conn.execute(
        f"""{sql}
            ORDER BY r.set_code, CAST(r.collector_number AS INTEGER), r.variant,
                     r.name COLLATE NOCASE""",
        params,
    ).fetchall()
    out = db.rows_to_dicts(rows)
    # Flag de recorte inferior (artes saga con linea de tipo en el art_crop).
    flags = {
        (r["set_code"], str(r["collector_number"]), r["variant"]): bool(r["image_crop_bottom"])
        for r in conn.execute(
            "SELECT set_code, collector_number, variant, image_crop_bottom FROM artcard_catalog"
        )
    }
    for item in out:
        key = (item.get("set_code"), str(item.get("collector_number")), item.get("variant"))
        item["image_crop_bottom"] = flags.get(key, False)
    return out


def create_artcard(conn, **fields) -> int:
    now = db.now_iso()
    variant = fields.get("variant") or "normal"
    if variant not in VARIANTS:
        raise ValueError(f"Variante de art card no valida: {variant}")
    status = fields.get("status") or "pending"
    if status not in STATUSES:
        raise ValueError(f"Estado no valido: {status}")
    owned = 1 if fields.get("owned") else (1 if status == "confirmed" else 0)
    cur = conn.execute(
        """INSERT INTO artcard_review
               (status, owned, name, set_code, collector_number, variant, scryfall_id,
                language, quantity, signed_gold, paired_playable, notes, source,
                created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            status,
            owned,
            fields.get("name"),
            (fields.get("set_code") or "").lower() or None,
            fields.get("collector_number"),
            variant,
            fields.get("scryfall_id"),
            fields.get("language"),
            max(1, int(fields.get("quantity") or 1)),
            1 if fields.get("signed_gold") else 0,
            fields.get("paired_playable"),
            fields.get("notes"),
            fields.get("source") or "manual",
            now,
            now,
        ),
    )
    return int(cur.lastrowid)


def update_artcard(conn, artcard_id: int, **fields) -> dict | None:
    allowed = {
        "status",
        "owned",
        "name",
        "set_code",
        "collector_number",
        "variant",
        "scryfall_id",
        "language",
        "quantity",
        "signed_gold",
        "paired_playable",
        "notes",
        "source",
    }
    patch = {k: v for k, v in fields.items() if k in allowed}
    if not patch:
        return get_artcard(conn, artcard_id)
    if "status" in patch and patch["status"] not in STATUSES:
        raise ValueError(f"Estado no valido: {patch['status']}")
    if "variant" in patch and patch["variant"] not in VARIANTS:
        raise ValueError(f"Variante no valida: {patch['variant']}")
    if "owned" in patch:
        patch["owned"] = 1 if patch["owned"] else 0
    if "set_code" in patch and patch["set_code"]:
        patch["set_code"] = str(patch["set_code"]).lower()
    if "signed_gold" in patch:
        patch["signed_gold"] = 1 if patch["signed_gold"] else 0
    if "quantity" in patch:
        patch["quantity"] = max(1, int(patch["quantity"]))
    patch["updated_at"] = db.now_iso()
    log_owned = "owned" in patch
    before = (
        activity.snapshot(conn, "artcard_review", "id = :id", {"id": artcard_id})
        if log_owned
        else []
    )
    assignments = ", ".join(f"{k} = :{k}" for k in patch)
    conn.execute(
        f"UPDATE artcard_review SET {assignments} WHERE id = :id",
        {**patch, "id": artcard_id},
    )
    result = get_artcard(conn, artcard_id)
    if log_owned and result is not None:
        after = activity.snapshot(conn, "artcard_review", "id = :id", {"id": artcard_id})
        activity_id = activity.record(
            conn,
            "artcard_owned",
            f"Arte {'añadida a' if result['owned'] else 'quitada de'} artes en colección: "
            f"{result.get('name') or artcard_id}",
            before={"artcard_review": before},
            after={"artcard_review": after},
        )
        if activity_id:
            result["activity_id"] = activity_id
    return result


def get_artcard(conn, artcard_id: int) -> dict | None:
    sql = _PRICE_OUTER_SQL.format(sid_sql=_ART_PRICE_SID_SQL, where="WHERE ar.id = :id")
    row = conn.execute(sql, {"id": artcard_id}).fetchone()
    if not row:
        return None
    data = dict(row)
    data["image_source"] = image_source(
        conn, data.get("set_code"), data.get("collector_number"), data.get("variant")
    )
    data["image_crop_bottom"] = image_crop_bottom(
        conn, data.get("set_code"), data.get("collector_number"), data.get("variant")
    )
    data["image_version"] = image_version(
        conn, data.get("set_code"), data.get("collector_number"), data.get("variant")
    )
    return data


def export_csv(conn, status: str | None = None) -> str:
    rows = list_artcards(conn, status=status)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=EXPORT_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue()


def flag_artcard_ownership(conn) -> dict:
    """Detecta art cards que entraron como propiedad (p.ej. desde el CSV) y las
    pasa a la lista de revision, sin borrar nada y sin contarlas como poseidas.

    Devuelve cuantas filas se han movido.
    """
    rows = conn.execute(
        """SELECT ci.id AS item_id, ci.quantity, ci.condition, ci.manabox_id,
                  v.id AS variant_id, v.scryfall_id, v.finish, v.language,
                  p.name, p.set_code, p.collector_number
           FROM collection_items ci
           JOIN variants v ON v.id = ci.variant_id
           JOIN printings p ON p.scryfall_id = v.scryfall_id
           WHERE ci.counts_as_owned = 1 AND p.is_art_series = 1"""
    ).fetchall()
    moved = 0
    for row in rows:
        existing = conn.execute(
            """SELECT id FROM artcard_review
               WHERE scryfall_id = ? AND variant = 'normal' AND status = 'pending'""",
            (row["scryfall_id"],),
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE artcard_review SET quantity = quantity + ?, updated_at = ? WHERE id = ?",
                (row["quantity"], db.now_iso(), existing["id"]),
            )
        else:
            create_artcard(
                conn,
                name=row["name"],
                set_code=row["set_code"],
                collector_number=row["collector_number"],
                variant="normal",
                scryfall_id=row["scryfall_id"],
                language=row["language"],
                quantity=row["quantity"],
                signed_gold=0,
                notes=None,
                source="import:artcard_detect",
            )
        conn.execute(
            "UPDATE collection_items SET counts_as_owned = 0, updated_at = ? WHERE id = ?",
            (db.now_iso(), row["item_id"]),
        )
        moved += 1
    return {"moved": moved}


#: Nota neutra: no se inventan datos del usuario.
POPULATE_NOTE = None


def populate_review_from_catalog(conn, limit: int | None = None) -> dict:
    """Carga en la lista de revision todas las art cards del catalogo auxiliar.

    - Idempotente: no duplica (clave set + numero + variante) y **no toca** las
      decisiones que ya existan (confirmada/descartada).
    - No marca nada como poseido: `artcard_review` es una lista aparte.
    - `signed_gold` se pone a 1 solo para la variante `gold_stamped`, que es su
      definicion; no se deduce del CSV.
    """
    rows = conn.execute(
        """SELECT * FROM artcard_catalog
           ORDER BY set_code, CAST(collector_number AS INTEGER), variant"""
    ).fetchall()
    if limit:
        rows = rows[:limit]

    created = 0
    skipped = 0
    for row in rows:
        exists = conn.execute(
            """SELECT id FROM artcard_review
               WHERE set_code = ? AND collector_number = ? AND variant = ?""",
            (row["set_code"], row["collector_number"], row["variant"]),
        ).fetchone()
        if exists:
            skipped += 1
            continue
        create_artcard(
            conn,
            name=row["name"],
            set_code=row["set_code"],
            collector_number=row["collector_number"],
            variant=row["variant"],
            scryfall_id=row["scryfall_id"],
            language="en",
            quantity=1,
            signed_gold=1 if row["variant"] == "gold_stamped" else 0,
            notes=POPULATE_NOTE,
            source="artcard_catalog",
        )
        created += 1
    return {"created": created, "skipped": skipped, "total": created + skipped}


#: Nombre del arte sin la coletilla " // ..." (los art cards repiten el nombre).
_ART_NAME_SPLIT = " // "


def base_card_name(art_name: str | None) -> str:
    """Nombre de la carta base de un arte: 'X // X' -> 'x' (minusculas)."""
    text = (art_name or "").split(_ART_NAME_SPLIT)[0].strip().lower()
    return text


def _num_key(value) -> int:
    try:
        return int(str(value or "").strip() or 0)
    except ValueError:
        return 0


def _illustration_ids(raw_json: str | None) -> list[str]:
    """IDs de ilustracion de una carta: el de arriba y los de sus caras."""
    try:
        card = json.loads(raw_json or "{}")
    except (TypeError, ValueError):
        return []
    ids: list[str] = []
    if card.get("illustration_id"):
        ids.append(str(card["illustration_id"]))
    for face in card.get("card_faces") or []:
        if face.get("illustration_id"):
            ids.append(str(face["illustration_id"]))
    return ids


def _base_printing_rows(conn) -> list[tuple[str, str, str, str]]:
    """(name_lower, scryfall_id, set_code, collector_number) de cartas base en ingles."""
    rows = conn.execute(
        """SELECT lower(name) AS name, scryfall_id, set_code, collector_number
           FROM printings
           WHERE lang = 'en' AND is_art_series = 0 AND is_stub = 0"""
    ).fetchall()
    return [
        (r["name"], r["scryfall_id"], (r["set_code"] or "").lower(), str(r["collector_number"] or ""))
        for r in rows
    ]


def _match_base_scryfall_id(rows: list[tuple[str, str, str, str]], art_name: str) -> str | None:
    """Carta base en ingles para un arte: nombre =, empieza por 'base // ' o
    termina en ' // base'. Prefiere el set fin (luego el resto, por numero)."""
    base = base_card_name(art_name)
    if not base:
        return None
    prefix, suffix = base + _ART_NAME_SPLIT, _ART_NAME_SPLIT + base
    matches = []
    for name, sid, set_code, number in rows:
        if name == base or name.startswith(prefix) or name.endswith(suffix):
            matches.append((0 if set_code == "fin" else 1, set_code, _num_key(number), number, sid))
    if not matches:
        return None
    matches.sort()
    return matches[0][4]


def _match_base_printing(conn, art_raw_json: str | None, art_name: str):
    """Carta base en ingles de un arte, por `illustration_id` (y nombre de respaldo).

    Scryfall guarda el arte de la art card en `card_faces[]`; sus IDs de
    ilustracion coinciden con los de la carta jugable. Se busca en printings en
    ingles no art_series cuyo raw_json contenga alguno de esos IDs. Si hubiera
    varias, se prefiere `fin`, luego `fic`, luego el resto.
    """
    ids = _illustration_ids(art_raw_json)
    if ids:
        marks = " OR ".join("raw_json LIKE ?" for _ in ids)
        rows = conn.execute(
            f"""SELECT scryfall_id, raw_json, set_code, collector_number
                FROM printings
                WHERE lang = 'en' AND is_art_series = 0 AND is_stub = 0
                  AND ({marks})""",
            [f"%{iid}%" for iid in ids],
        ).fetchall()
        wanted = set(ids)
        matches = []
        for row in rows:
            if wanted & set(_illustration_ids(row["raw_json"])):
                set_code = (row["set_code"] or "").lower()
                rank = 0 if set_code == "fin" else 1 if set_code == "fic" else 2
                number = str(row["collector_number"] or "")
                matches.append((rank, _num_key(number), number, row))
        if matches:
            matches.sort(key=lambda m: m[:3])
            return matches[0][3]
        return None

    # Respaldo por nombre (bases sin illustration_id, p. ej. datos antiguos).
    sid = _match_base_scryfall_id(_base_printing_rows(conn), art_name)
    if not sid:
        return None
    return conn.execute(
        """SELECT scryfall_id, raw_json, set_code, collector_number
           FROM printings WHERE scryfall_id = ?""",
        (sid,),
    ).fetchone()


def _art_uris_from_card(
    raw_json: str | None,
    base: str | None = None,
    illustration_ids: list[str] | None = None,
) -> tuple[str | None, str | None, int]:
    """(art_crop, art, recortar_abajo) de la carta o de la cara que coincide.

    `recortar_abajo` es 1 cuando el arte es de una Saga: su art_crop vertical
    incluye un trozo de la linea de tipo y hay que recortar el 10% inferior.
    """
    try:
        card = json.loads(raw_json or "{}")
    except (TypeError, ValueError):
        return None, None, 0
    wanted = set(illustration_ids or [])

    def pick(uris: dict, type_line: str | None):
        if not uris.get("art_crop"):
            return None
        bottom = 1 if "saga" in (type_line or "").lower() else 0
        return uris["art_crop"], uris.get("art"), bottom

    if card.get("illustration_id") in wanted:
        got = pick(card.get("image_uris") or {}, card.get("type_line"))
        if got:
            return got
    faces = card.get("card_faces") or []
    for face in faces:
        if face.get("illustration_id") in wanted:
            got = pick(face.get("image_uris") or {}, face.get("type_line"))
            if got:
                return got
    # Sin coincidencia por ID (o datos antiguos): comportamiento anterior.
    got = pick(card.get("image_uris") or {}, card.get("type_line"))
    if got:
        return got
    for face in faces:
        if base and (face.get("name") or "").strip().lower() == base:
            got = pick(face.get("image_uris") or {}, face.get("type_line"))
            if got:
                return got
    for face in faces:
        got = pick(face.get("image_uris") or {}, face.get("type_line"))
        if got:
            return got
    return None, None, 0


def find_base_art(conn, art_name: str) -> tuple[str | None, str | None]:
    """(art_crop, art) de la carta base en ingles que corresponde a un arte."""
    row = _match_base_printing(conn, None, art_name)
    if not row:
        return None, None
    crop, art, _ = _art_uris_from_card(row["raw_json"], base_card_name(art_name))
    return crop, art


#: Blueprints de CardTrader: la art card AFIN normal (sin firma) existe alli.
CARDTRADER_BLUEPRINTS_URL = (
    "https://www.cardtrader.com/en-EU/games/magic/expansions/"
    "final-fantasy-art-series/categories/magic-token-emblem/"
    "blueprints_search.json?page={page}&per_page=200"
)


def import_cardtrader_images(conn, user_agent: str | None = None) -> int:
    """Trae de CardTrader las imagenes de las artes AFIN normales (sin firma).

    Scryfall solo publica la art card con firma dorada; CardTrader tiene los
    blueprints de las dos variantes. Se guardan como `image_normal` de la fila
    'normal' (misma imagen para tarjeta y detalle). Devuelve filas actualizadas.
    """
    import urllib.request

    headers = {
        "User-Agent": user_agent or "ff-mtg/0.1",
        "Accept": "application/json",
    }
    urls: dict[int, str] = {}
    page = 1
    while page <= 20:
        url = CARDTRADER_BLUEPRINTS_URL.format(page=page)
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            break
        blueprints = data.get("blueprints") or []
        if not blueprints:
            break
        for bp in blueprints:
            if bp.get("version"):
                continue  # dorada: se queda con la imagen de Scryfall
            number = str(bp.get("collector_number") or "").lstrip("A")
            if not number.isdigit():
                continue
            image = (bp.get("image") or {}).get("url")
            if image:
                urls[int(number)] = "https://www.cardtrader.com" + image
        page += 1
    if not urls:
        return 0

    updated = 0
    for number, image_url in urls.items():
        cur = conn.execute(
            """UPDATE artcard_catalog
                  SET image_normal = ?, image_art_crop = NULL, image_art = NULL,
                      image_crop_bottom = 0, source = 'cardtrader:art_series'
                WHERE set_code = 'afin' AND variant = 'normal'
                  AND CAST(collector_number AS INTEGER) = ?
                  AND COALESCE(image_normal, '') != ?""",
            (image_url, number, image_url),
        )
        updated += cur.rowcount or 0
    return updated


def resolve_catalog_images(conn) -> int:
    """Rellena el `art_crop` de las artes AFIN normales que no tengan imagen propia.

    Ya NO se usa para pintar: la variante normal de AFIN tiene su blueprint de
    CardTrader (la art card sin firma). Esto solo rellena el dato auxiliar de las
    filas que sigan sin imagen propia (por ejemplo, si se anaden artes nuevas).
    Las filas con imagen de CardTrader no se tocan.
    """
    conn.execute(
        """UPDATE artcard_catalog
           SET image_art_crop = NULL, image_art = NULL, image_crop_bottom = 0
           WHERE NOT (set_code = 'afin' AND variant = 'normal')
             AND (image_art_crop IS NOT NULL OR image_art IS NOT NULL
                  OR image_crop_bottom != 0)"""
    )
    rows = conn.execute(
        """SELECT ac.id, ac.name, ac.collector_number, ac.image_art_crop,
                  ac.image_art, ac.image_crop_bottom, p.raw_json AS art_raw
           FROM artcard_catalog ac
           LEFT JOIN printings p ON p.scryfall_id = ac.scryfall_id
           WHERE ac.set_code = 'afin' AND ac.variant = 'normal'
             AND ac.image_normal NOT LIKE '%cardtrader%'"""
    ).fetchall()
    updated = 0
    for item in rows:
        match = _match_base_printing(conn, item["art_raw"], item["name"])
        if not match:
            continue
        ids = _illustration_ids(item["art_raw"])
        crop, art, bottom = _art_uris_from_card(
            match["raw_json"], base_card_name(item["name"]), ids
        )
        if not crop:
            continue
        if (crop, art, int(bottom)) == (
            item["image_art_crop"], item["image_art"], int(item["image_crop_bottom"] or 0)
        ):
            continue
        conn.execute(
            """UPDATE artcard_catalog
               SET image_art_crop = ?, image_art = ?, image_crop_bottom = ?
               WHERE id = ?""",
            (crop, art, int(bottom), item["id"]),
        )
        updated += 1
    return updated


def image_source(conn, set_code, collector_number, variant) -> str:
    """Origen de la imagen: 'cardtrader' (art card sin firma) o 'scryfall'."""
    row = conn.execute(
        """SELECT image_normal FROM artcard_catalog
           WHERE set_code = ? AND collector_number = ? AND variant = ?""",
        ((set_code or "").lower(), str(collector_number or ""), variant or "normal"),
    ).fetchone()
    if row and "cardtrader" in (row["image_normal"] or ""):
        return "cardtrader"
    return "scryfall"


def image_version(conn, set_code, collector_number, variant) -> str:
    """Hash corto de la URL de la imagen.

    Se anade a la URL (`&v=...`) para que el navegador no siga sirviendo la
    imagen vieja de su cache cuando la fuente cambia.
    """
    row = conn.execute(
        """SELECT image_normal, image_art_crop FROM artcard_catalog
           WHERE set_code = ? AND collector_number = ? AND variant = ?""",
        ((set_code or "").lower(), str(collector_number or ""), variant or "normal"),
    ).fetchone()
    if not row:
        return ""
    url = row["image_art_crop"] or row["image_normal"] or ""
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:10] if url else ""


def image_crop_bottom(conn, set_code, collector_number, variant) -> bool:
    """True si el art_crop es vertical de Saga y hay que recortar el 10% inferior."""
    row = conn.execute(
        """SELECT image_crop_bottom FROM artcard_catalog
           WHERE set_code = ? AND collector_number = ? AND variant = ?""",
        ((set_code or "").lower(), str(collector_number or ""), variant or "normal"),
    ).fetchone()
    return bool(row and row["image_crop_bottom"])


def catalog_image_url(conn, set_code, collector_number, variant, size: str = "normal") -> str | None:
    """URL de la imagen de una art card en el catalogo auxiliar.

    Se usa la imagen de la art card (`image_normal`):
    - AFIN normal: blueprint de CardTrader, la art card SIN la firma dorada.
    - gold_stamped y AFIC: la imagen de Scryfall (firmada en AFIN dorada).

    La misma imagen sirve para la miniatura y para el detalle; el tamano se
    cambia en la propia URL cuando el servidor la tiene (Scryfall).
    """
    row = conn.execute(
        """SELECT image_normal FROM artcard_catalog
           WHERE set_code = ? AND collector_number = ? AND variant = ?""",
        ((set_code or "").lower(), str(collector_number or ""), variant or "normal"),
    ).fetchone()
    if not row:
        return None
    url = row["image_normal"]
    if not url:
        return None
    if size in ("small", "large") and "/normal/" in url:
        url = url.replace("/normal/", f"/{size}/")
    return url


def _cache_suffix(url: str) -> str:
    path = (url or "").lower().split("?", 1)[0]
    if path.endswith(".webp"):
        return ".webp"
    if path.endswith(".png"):
        return ".png"
    return ".jpg"


def _cache_path(conn, artcard_id: int, variant: str, size: str, url: str):
    """Ruta de cache con hash corto de la URL: si cambia la imagen, cambia el fichero."""
    from . import config

    safe_variant = "gold" if variant == "gold_stamped" else "normal"
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]
    name = f"artcard_{artcard_id}_{safe_variant}_{size}_{digest}{_cache_suffix(url)}"
    return config.image_cache_dir() / name


def _legacy_cache_path(artcard_id: int, variant: str, size: str):
    """Nombre antiguo (sin hash): guardaba la imagen firmada; se borra al migrar."""
    from . import config

    safe_variant = "gold" if variant == "gold_stamped" else "normal"
    return config.image_cache_dir() / f"artcard_{artcard_id}_{safe_variant}_{size}.jpg"


def get_artcard_image(
    conn,
    artcard_id: int,
    size: str = "normal",
    allow_download: bool = True,
    user_agent: str | None = None,
):
    """Imagen de una art card, descargada bajo demanda y cacheada localmente.

    La cache incluye un hash de la URL: al corregir la imagen (art_crop sin firma
    para AFIN normal) no se sirve la version vieja. Los ficheros antiguos
    `artcard_<id>_<variante>_<size>.jpg` se eliminan al pasar por aqui.
    """
    import urllib.request

    from . import config

    row = conn.execute(
        "SELECT set_code, collector_number, variant FROM artcard_review WHERE id = ?",
        (artcard_id,),
    ).fetchone()
    if not row:
        return None
    url = catalog_image_url(conn, row["set_code"], row["collector_number"], row["variant"], size)
    if not url:
        return None

    config.ensure_dirs()
    cache = _cache_path(conn, artcard_id, row["variant"], size, url)
    if cache.exists() and cache.stat().st_size > 0:
        return cache
    legacy = _legacy_cache_path(artcard_id, row["variant"], size)
    if legacy.exists():
        try:
            legacy.unlink()
        except OSError:
            pass
    if not allow_download:
        return None

    ua = user_agent or config.load_settings()["scryfall_user_agent"]
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read()
    except Exception:
        return None
    if not data:
        return None
    tmp = cache.with_suffix(cache.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(cache)
    return cache


def catalog_candidates(conn, limit: int = 200) -> list[dict]:
    """Art cards del catalogo auxiliar que aun no estan en la lista de revision."""
    rows = conn.execute(
        """SELECT ac.* FROM artcard_catalog ac
           WHERE NOT EXISTS (
               SELECT 1 FROM artcard_review ar
               WHERE ar.set_code = ac.set_code
                 AND ar.collector_number = ac.collector_number
                 AND ar.variant = ac.variant
           )
           ORDER BY ac.set_code, CAST(ac.collector_number AS INTEGER)
           LIMIT ?""",
        (limit,),
    ).fetchall()
    return db.rows_to_dicts(rows)


def add_from_catalog(conn, artcard_catalog_id: int) -> int | None:
    """Anade a revision una art card del catalogo auxiliar (normal o gold_stamped)."""
    row = conn.execute(
        "SELECT * FROM artcard_catalog WHERE id = ?", (artcard_catalog_id,)
    ).fetchone()
    if not row:
        return None
    return create_artcard(
        conn,
        name=row["name"],
        set_code=row["set_code"],
        collector_number=row["collector_number"],
        variant=row["variant"],
        scryfall_id=row["scryfall_id"],
        language="en",
        quantity=1,
        signed_gold=1 if row["variant"] == "gold_stamped" else 0,
        notes=row["notes"],
        source="artcard_catalog",
    )
