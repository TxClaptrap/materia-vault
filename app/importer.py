# SPDX-License-Identifier: MIT
"""Importacion del CSV de ManaBox sin perder ni un campo.

El CSV tiene 18 columnas y 1776 filas (1931 unidades). Cada fila se guarda
completa en collection_items.raw_json, ademas de mapearse a columnas propias.
Si el Scryfall ID de una fila todavia no esta en el catalogo, se crea una
IMPRESION PROVISIONAL (is_stub=1) para no bloquear la importacion: cuando el
sincronizador traiga la carta real, se enriquece sin perder la propiedad.
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

from . import backup, catalog, db, history
from .variants import normalize_finish, normalize_language

#: Cabeceras esperadas del export de ManaBox.
EXPECTED_COLUMNS = [
    "Name",
    "Set code",
    "Set name",
    "Collector number",
    "Foil",
    "Rarity",
    "Quantity",
    "ManaBox ID",
    "Scryfall ID",
    "Purchase price",
    "Misprint",
    "Altered",
    "Signed",
    "Condition",
    "Language",
    "Proxy",
    "Purchase price currency",
    "Added",
]


def _bool(value: str | None) -> int:
    return 1 if str(value or "").strip().lower() in ("true", "1", "yes", "si", "sí") else 0


def _float(value: str | None) -> float | None:
    text = str(value or "").strip().replace(",", ".")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _int(value: str | None, default: int = 0) -> int:
    try:
        return int(str(value or "").strip())
    except ValueError:
        return default


def import_key(
    scryfall_id: str,
    finish: str,
    language: str,
    condition: str,
    purchase_price: float | None,
    added_at: str | None,
    manabox_id: str | None,
) -> str:
    """Huella estable de una fila del CSV.

    No se usa ManaBox ID como clave: identifica la IMPRESION, asi que la misma
    carta en normal y foil comparte ID. Con la huella, reimportar el mismo
    fichero actualiza en vez de duplicar, y normal/foil siguen siendo filas
    distintas.
    """
    raw = "|".join(
        [
            scryfall_id,
            finish,
            language,
            condition,
            "" if purchase_price is None else f"{purchase_price:.4f}",
            added_at or "",
            manabox_id or "",
        ]
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def read_csv(path: str | Path) -> list[dict]:
    path = Path(path)
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        return [dict(row) for row in reader]


def _ensure_stub_printing(conn, row: dict, scryfall_id: str) -> None:
    """Crea una impresion provisional si el catalogo aun no la conoce."""
    exists = conn.execute(
        "SELECT 1 FROM printings WHERE scryfall_id = ?", (scryfall_id,)
    ).fetchone()
    if exists:
        return
    now = db.now_iso()
    conn.execute(
        """INSERT INTO printings
               (scryfall_id, name, set_code, set_name, collector_number,
                collector_number_sort, rarity, lang, finishes, is_stub, source,
                raw_json, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,1,'manabox_stub',?,?,?)""",
        (
            scryfall_id,
            row.get("Name") or "",
            (row.get("Set code") or "").lower(),
            row.get("Set name"),
            row.get("Collector number"),
            _int(row.get("Collector number"), 0) or None,
            row.get("Rarity"),
            normalize_language(row.get("Language")),
            json.dumps([normalize_finish(row.get("Foil"))]),
            json.dumps(row, ensure_ascii=False),
            now,
            now,
        ),
    )


def import_csv(
    conn,
    path: str | Path,
    batch: str | None = None,
    progress=None,
) -> dict:
    """Importa (o reimporta) el CSV. Idempotente por ManaBox ID."""
    rows = read_csv(path)
    batch = batch or db.now_iso()
    backup_path = backup.backup_before_write("import", conn=conn)
    stats = {
        "rows": 0,
        "units": 0,
        "created": 0,
        "updated": 0,
        "stubs": 0,
        "variants_created": 0,
        "skipped": 0,
        "backup": str(backup_path) if backup_path else None,
        "errors": [],
    }
    log_id = db.log_start(conn, "import", f"Importando {path}")

    with db.transaction(conn):
        for index, row in enumerate(rows, start=2):
            try:
                scryfall_id = (row.get("Scryfall ID") or "").strip()
                if not scryfall_id:
                    stats["skipped"] += 1
                    stats["errors"].append(f"fila {index}: sin Scryfall ID")
                    continue

                finish = normalize_finish(row.get("Foil"))
                language = normalize_language(row.get("Language"))
                quantity = max(1, _int(row.get("Quantity"), 1))

                before = conn.execute(
                    "SELECT 1 FROM printings WHERE scryfall_id=?", (scryfall_id,)
                ).fetchone()
                _ensure_stub_printing(conn, row, scryfall_id)
                if not before:
                    stats["stubs"] += 1

                variants_before = conn.execute(
                    "SELECT COUNT(*) AS n FROM variants WHERE scryfall_id=?", (scryfall_id,)
                ).fetchone()["n"]
                catalog.ensure_variants(conn, scryfall_id, [finish], language)
                variants_after = conn.execute(
                    "SELECT COUNT(*) AS n FROM variants WHERE scryfall_id=?", (scryfall_id,)
                ).fetchone()["n"]
                stats["variants_created"] += variants_after - variants_before

                variant = conn.execute(
                    "SELECT id FROM variants WHERE scryfall_id=? AND finish=? AND language=?",
                    (scryfall_id, finish, language),
                ).fetchone()
                if not variant:
                    stats["skipped"] += 1
                    stats["errors"].append(f"fila {index}: no se pudo crear la variante")
                    continue

                manabox_id = (row.get("ManaBox ID") or "").strip() or None
                condition = (row.get("Condition") or "near_mint").strip() or "near_mint"
                purchase_price = _float(row.get("Purchase price"))
                added_at = (row.get("Added") or "").strip() or None
                key = import_key(
                    scryfall_id, finish, language, condition, purchase_price, added_at, manabox_id
                )
                payload = {
                    "variant_id": int(variant["id"]),
                    "quantity": quantity,
                    "condition": condition,
                    "purchase_price": purchase_price,
                    "purchase_currency": (row.get("Purchase price currency") or "").strip() or None,
                    "added_at": added_at,
                    "manabox_id": manabox_id,
                    "import_key": key,
                    "misprint": _bool(row.get("Misprint")),
                    "altered": _bool(row.get("Altered")),
                    "signed": _bool(row.get("Signed")),
                    "proxy": _bool(row.get("Proxy")),
                    "raw_json": json.dumps(row, ensure_ascii=False),
                    "import_batch": batch,
                    "now": db.now_iso(),
                }

                existing = conn.execute(
                    "SELECT id FROM collection_items WHERE import_key = ?", (key,)
                ).fetchone()
                if existing:
                    conn.execute(
                        """UPDATE collection_items SET
                               variant_id=:variant_id, quantity=:quantity,
                               condition=:condition, purchase_price=:purchase_price,
                               purchase_currency=:purchase_currency, added_at=:added_at,
                               manabox_id=:manabox_id, misprint=:misprint,
                               altered=:altered, signed=:signed, proxy=:proxy,
                               raw_json=:raw_json, import_batch=:import_batch,
                               updated_at=:now
                           WHERE id=:id""",
                        {**payload, "id": int(existing["id"])},
                    )
                    stats["updated"] += 1
                else:
                    conn.execute(
                        """INSERT INTO collection_items
                               (variant_id, quantity, condition, purchase_price,
                                purchase_currency, added_at, manabox_id, import_key,
                                misprint, altered, signed, proxy, raw_json,
                                import_batch, source, created_at, updated_at)
                           VALUES (:variant_id, :quantity, :condition, :purchase_price,
                                   :purchase_currency, :added_at, :manabox_id, :import_key,
                                   :misprint, :altered, :signed, :proxy, :raw_json,
                                   :import_batch, 'manabox', :now, :now)""",
                        payload,
                    )
                    stats["created"] += 1

                stats["rows"] += 1
                stats["units"] += quantity
            except Exception as exc:  # una fila mala no aborta la importacion
                stats["skipped"] += 1
                stats["errors"].append(f"fila {index}: {exc}")

        # Las cartas de sets pendientes que el usuario YA tiene se incluyen en el
        # catalogo como inclusiones por carta, con motivo y fuente auditables.
        stats["card_inclusions"] = seed_inclusions_from_collection(conn)
        # El histórico de valor debe tener el dia de hoy tras importar.
        history.snapshot_value(conn)

    db.log_finish(
        conn,
        log_id,
        "ok" if not stats["errors"] else "partial",
        f"{stats['rows']} filas, {stats['units']} unidades",
        {k: v for k, v in stats.items() if k != "errors"},
    )
    if progress:
        progress(stats)
    return stats


def seed_inclusions_from_collection(conn) -> int:
    """Marca como incluidas (por carta) las cartas FF que el usuario posee y
    cuyo set no esta incluido (SLD, PMEI, SCH...). Motivo y fuente auditables."""
    rows = conn.execute(
        """SELECT DISTINCT p.scryfall_id, p.set_code, p.name
           FROM printings p
           WHERE p.is_stub = 0
             AND p.set_code NOT IN (
                 SELECT set_code FROM catalog_inclusion
                 WHERE scope='set' AND status='included'
             )
             AND p.scryfall_id IN (
                 SELECT v.scryfall_id FROM variants v
                 JOIN collection_items ci ON ci.variant_id = v.id
             )"""
    ).fetchall()
    count = 0
    for row in rows:
        catalog.record_card_inclusion(
            conn,
            row["scryfall_id"],
            "included",
            f"presente en la coleccion del usuario (set {row['set_code']})",
            "manabox_csv",
            auto=False,
            decided_by="import",
        )
        count += 1
    return count
