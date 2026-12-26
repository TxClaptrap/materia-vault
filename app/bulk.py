# SPDX-License-Identifier: MIT
"""Bulk de Scryfall y auditoria del catalogo.

IMPORTANTE (documentacion oficial de Scryfall):
  * `default_cards` trae cada carta **en ingles o en el idioma impreso si solo
    existe en uno**. NO sirve para auditar todos los idiomas.
  * `all_cards` contiene **todos los objetos en todos los idiomas** (~219 MB
    comprimidos). Es el que se usa aqui.

Se descarga UNA vez en `data/cache/bulk/` y se procesa en streaming gzip+JSONL,
sin cargar el fichero entero en RAM. No se descargan imagenes.

La auditoria compara lo que *deberia* estar (sets incluidos, reglas curadas,
promo_types ff y cartas incluidas a mano) contra lo que hay en `printings` y
`variants`, e inserta lo que falte dejando fuente y motivo.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
import time
import urllib.request
from pathlib import Path

from . import catalog, config, db
from .variants import finishes_from_scryfall

BULK_API = "https://api.scryfall.com/bulk-data"
BULK_TYPE = "all_cards"
#: Margen de seguridad sobre el tamano comprimido.
DISK_MARGIN_BYTES = 100 * 1024 * 1024


def bulk_dir() -> Path:
    return config.cache_dir() / "bulk"


def meta_path() -> Path:
    return bulk_dir() / "bulk_meta.json"


def audit_path() -> Path:
    return bulk_dir() / "audit.json"


def _headers() -> dict:
    settings = config.load_settings()
    return {
        "User-Agent": settings.get("scryfall_user_agent", "ff-mtg/0.4"),
        "Accept": "application/json",
    }


def remote_meta(bulk_type: str = BULK_TYPE) -> dict:
    """Metadatos del bulk en Scryfall (fecha, tamano, URL)."""
    req = urllib.request.Request(BULK_API, headers=_headers())
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    for item in data.get("data", []):
        if item.get("type") == bulk_type:
            return {
                "type": bulk_type,
                "updated_at": item.get("updated_at"),
                "compressed_size": item.get("compressed_size"),
                "download_uri": item.get("jsonl_download_uri") or item.get("download_uri"),
            }
    raise RuntimeError(f"Scryfall no ofrece el bulk {bulk_type}")


def local_meta() -> dict | None:
    path = meta_path()
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def disk_space_ok(required_bytes: int) -> tuple[bool, int]:
    """Comprueba que hay sitio para el bulk (comprimido + margen)."""
    free = shutil.disk_usage(str(bulk_dir())).free if bulk_dir().exists() else shutil.disk_usage(".").free
    needed = int(required_bytes) + DISK_MARGIN_BYTES
    return free >= needed, free


def ensure_bulk(force: bool = False, progress=None, bulk_type: str = BULK_TYPE) -> dict:
    """Descarga el bulk si falta o si Scryfall lo ha actualizado."""
    bulk_dir().mkdir(parents=True, exist_ok=True)
    remote = remote_meta(bulk_type)
    local = local_meta()
    target = bulk_dir() / f"{bulk_type}.jsonl.gz"

    if (
        not force
        and local
        and target.exists()
        and local.get("type") == bulk_type
        and local.get("updated_at") == remote.get("updated_at")
        and local.get("bytes") == target.stat().st_size
    ):
        return {**local, "downloaded": False, "path": str(target)}

    ok, free = disk_space_ok(remote.get("compressed_size") or 0)
    if not ok:
        raise RuntimeError(
            f"No hay espacio suficiente: {free / 1e6:.0f} MB libres, "
            f"se necesitan ~{(remote.get('compressed_size', 0) + DISK_MARGIN_BYTES) / 1e6:.0f} MB"
        )

    if progress:
        progress(f"Descargando {bulk_type} ({(remote.get('compressed_size') or 0) / 1e6:.0f} MB)...")
    tmp = target.with_suffix(".gz.part")
    digest = hashlib.sha256()
    req = urllib.request.Request(remote["download_uri"], headers=_headers())
    start = time.time()
    with urllib.request.urlopen(req, timeout=600) as resp, tmp.open("wb") as fh:
        while True:
            chunk = resp.read(1024 * 512)
            if not chunk:
                break
            digest.update(chunk)
            fh.write(chunk)
    tmp.replace(target)
    meta = {
        **remote,
        "bytes": target.stat().st_size,
        "sha256": digest.hexdigest(),
        "path": str(target),
        "downloaded_at": db.now_iso(),
        "seconds": round(time.time() - start, 1),
    }
    meta_path().write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return {**meta, "downloaded": True}


def _iter_cards(path: Path):
    """Itera cartas en streaming desde un JSONL.gz."""
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def _is_paper(card: dict) -> bool:
    if card.get("digital"):
        return False
    games = card.get("games")
    return True if not games else "paper" in games


def scan(conn, path: str | Path | None = None, progress=None, max_lines: int | None = None) -> dict:
    """Descubrimiento rapido: que huele a Final Fantasy en el bulk."""
    target = Path(path) if path else bulk_dir() / f"{BULK_TYPE}.jsonl.gz"
    if not target.exists():
        raise FileNotFoundError(f"No existe el bulk: {target}")

    included = set(catalog.included_sets(conn))
    pending = set(catalog.pending_sets(conn))
    flavor_terms, name_terms = catalog.build_ff_terms(conn)
    known = {
        row["scryfall_id"]
        for row in conn.execute("SELECT scryfall_id FROM printings WHERE is_stub=0")
    }

    stats = {
        "lines": 0,
        "paper": 0,
        "promo_hits": 0,
        "flavor_hits": 0,
        "name_hits": 0,
        "new_promo": 0,
        "new_flavor": 0,
        "new_name": 0,
        "sets": {},
        "errors": [],
    }
    findings: list[dict] = []

    for card in _iter_cards(target):
        stats["lines"] += 1
        if max_lines and stats["lines"] > max_lines:
            break
        if not _is_paper(card):
            continue
        stats["paper"] += 1

        set_code = (card.get("set") or "").lower()
        ff_types = catalog.ff_promo_types(card)
        flavor = catalog.normalize_term(card.get("flavor_name"))
        name = catalog.normalize_term(card.get("name"))

        kind = None
        if ff_types:
            kind = "promo_types"
            stats["promo_hits"] += 1
        elif flavor and flavor in flavor_terms:
            kind = "flavor_name"
            stats["flavor_hits"] += 1
        elif name and name in name_terms and set_code not in included:
            kind = "name_match"
            stats["name_hits"] += 1
        if not kind:
            continue

        is_new = card["id"] not in known
        if is_new:
            stats[f"new_{kind.split('_')[0]}"] += 1
        stats["sets"][set_code] = stats["sets"].get(set_code, 0) + 1
        findings.append(
            {
                "scryfall_id": card["id"],
                "set_code": set_code,
                "collector_number": card.get("collector_number"),
                "name": card.get("name"),
                "flavor_name": card.get("flavor_name"),
                "lang": card.get("lang"),
                "promo_types": card.get("promo_types") or [],
                "kind": kind,
                "is_new": is_new,
                "set_included": set_code in included,
                "set_pending": set_code in pending,
            }
        )
        if progress and stats["lines"] % 100000 == 0:
            progress(f"{stats['lines']} lineas, {len(findings)} hallazgos")

    out = bulk_dir() / "ff_scan.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"stats": stats, "findings": findings}, ensure_ascii=False), encoding="utf-8"
    )
    stats["findings_file"] = str(out)
    stats["findings"] = len(findings)
    return stats


def apply_findings(conn, client=None, progress=None, include_name_candidates: bool = False) -> dict:
    """Incluye los hallazgos fuertes y (opcionalmente) registra candidatas los debiles."""
    path = bulk_dir() / "ff_scan.json"
    if not path.exists():
        raise FileNotFoundError("Ejecuta antes el escaneo del bulk")
    data = json.loads(path.read_text(encoding="utf-8"))
    findings = data.get("findings", [])

    included = set(catalog.included_sets(conn))
    stats = {
        "included": 0,
        "candidates": 0,
        "skipped": 0,
        "name_hits_ignored": 0,
        "errors": [],
    }

    for item in findings:
        if progress:
            progress(f"Aplicando {item['set_code']} {item['collector_number']}", stats)
        try:
            if item["kind"] in ("promo_types", "flavor_name"):
                if item["set_code"] in included:
                    stats["skipped"] += 1
                    continue
                reason = (
                    f"bulk {BULK_TYPE}: promo_types FF {','.join(item['promo_types'])}"
                    if item["kind"] == "promo_types"
                    else f"bulk {BULK_TYPE}: flavor_name '{item['flavor_name']}' en catalogo FF"
                )
                source = f"bulk:{item['kind']}"
                if client is not None:
                    card = client.card(item["scryfall_id"])
                    catalog.upsert_printing(conn, card, inclusion_source="bulk")
                catalog.record_card_inclusion(
                    conn,
                    item["scryfall_id"],
                    "included",
                    reason,
                    source,
                    auto=False,
                    decided_by="bulk",
                )
                from . import curation

                curation.record_decision(
                    conn,
                    item["scryfall_id"],
                    item["set_code"],
                    item["collector_number"],
                    item["name"],
                    item["lang"],
                    "included",
                    reason,
                    source,
                    "bulk-scan",
                    decided_by="bulk",
                )
                stats["included"] += 1
            else:
                if not include_name_candidates:
                    stats["name_hits_ignored"] += 1
                    continue
                if catalog.register_candidate(
                    conn,
                    {
                        "id": item["scryfall_id"],
                        "set": item["set_code"],
                        "name": item["name"],
                        "flavor_name": item["flavor_name"],
                        "collector_number": item["collector_number"],
                        "lang": item["lang"],
                    },
                    f"bulk {BULK_TYPE}: nombre coincide con el catalogo FF",
                    "bulk:name_match",
                ):
                    stats["candidates"] += 1
                else:
                    stats["skipped"] += 1
        except Exception as exc:
            stats["errors"].append(f"{item['scryfall_id']}: {exc}")
    return stats


# --------------------------------------------------------------------------
# Auditoria completa
# --------------------------------------------------------------------------
def expected_from_bulk(conn, path: str | Path | None = None, progress=None) -> dict:
    """Recorre all_cards y devuelve lo que DEBERIA estar en el catalogo.

    Devuelve {scryfall_id: {"card": {...}, "reason": str, "source": str,
    "inclusion_source": str}}.
    """
    from . import curation

    target = Path(path) if path else bulk_dir() / f"{BULK_TYPE}.jsonl.gz"
    if not target.exists():
        raise FileNotFoundError(f"No existe el bulk: {target}")

    included = set(catalog.included_sets(conn))
    curated = curation.curated_index()
    included_cards = set(catalog.included_card_ids(conn))

    expected: dict[str, dict] = {}
    lines = 0
    for card in _iter_cards(target):
        lines += 1
        if progress and lines % 200000 == 0:
            progress(f"{lines} lineas, {len(expected)} esperadas")
        if not _is_paper(card):
            continue
        sid = card.get("id")
        if not sid:
            continue
        set_code = (card.get("set") or "").lower()
        number = str(card.get("collector_number") or "")
        ff_types = catalog.ff_promo_types(card)

        rule = curated.get((set_code, number))
        if set_code in included:
            reason, source, origin = f"set incluido: {set_code}", "scryfall:set", "set"
        elif rule:
            reason = f"regla curada {rule['id']}: {rule['evidence']}"
            source, origin = rule["source"], "curated"
        elif ff_types:
            reason = f"promo_types FF {','.join(ff_types)}"
            source, origin = "scryfall:promo_types", "promo_types"
        elif sid in included_cards:
            reason, source, origin = "incluida por carta", "catalog_inclusion", "manual"
        else:
            continue
        expected[sid] = {
            "card": card,
            "reason": reason,
            "source": source,
            "inclusion_source": origin,
        }
    return expected


def audit_catalog(conn, path: str | Path | None = None, progress=None, apply: bool = True) -> dict:
    """Audita el catalogo completo contra all_cards e inserta lo que falte."""
    target = Path(path) if path else bulk_dir() / f"{BULK_TYPE}.jsonl.gz"
    expected = expected_from_bulk(conn, target, progress=progress)

    known = {
        row["scryfall_id"]: row
        for row in conn.execute("SELECT scryfall_id, finishes FROM printings")
    }
    missing_ids = [sid for sid in expected if sid not in known]
    missing_variants: list[dict] = []
    for sid, item in expected.items():
        if sid not in known:
            continue
        want = set(finishes_from_scryfall(item["card"]))
        have = {
            row["finish"]
            for row in conn.execute("SELECT finish FROM variants WHERE scryfall_id = ?", (sid,))
        }
        diff = sorted(want - have)
        if diff:
            missing_variants.append(
                {
                    "scryfall_id": sid,
                    "set_code": (item["card"].get("set") or "").lower(),
                    "collector_number": item["card"].get("collector_number"),
                    "lang": item["card"].get("lang"),
                    "missing_finishes": diff,
                }
            )

    inserted = 0
    variants_added = 0
    errors: list[str] = []
    if apply:
        for sid in missing_ids:
            item = expected[sid]
            try:
                catalog.upsert_printing(conn, item["card"], inclusion_source=item["inclusion_source"])
                catalog.record_card_inclusion(
                    conn,
                    sid,
                    "included",
                    f"auditoria {BULK_TYPE}: {item['reason']}",
                    item["source"],
                    auto=False,
                    decided_by="audit",
                )
                inserted += 1
            except Exception as exc:
                errors.append(f"{sid}: {exc}")
        for item in missing_variants:
            try:
                catalog.ensure_variants(
                    conn,
                    item["scryfall_id"],
                    item["missing_finishes"],
                    item["lang"] or "en",
                )
                variants_added += len(item["missing_finishes"])
            except Exception as exc:
                errors.append(f"variantes {item['scryfall_id']}: {exc}")

    # Diferencias que quedan DESPUES de aplicar.
    known_after = {
        row["scryfall_id"]
        for row in conn.execute("SELECT scryfall_id FROM printings")
    }
    pending_ids = [sid for sid in expected if sid not in known_after]
    pending_variants = 0
    for sid, item in expected.items():
        if sid not in known_after:
            continue
        want = set(finishes_from_scryfall(item["card"]))
        have = {
            row["finish"]
            for row in conn.execute("SELECT finish FROM variants WHERE scryfall_id = ?", (sid,))
        }
        pending_variants += len(want - have)

    meta = local_meta() or {}
    result = {
        "type": BULK_TYPE,
        "bulk_updated_at": meta.get("updated_at"),
        "bulk_bytes": meta.get("bytes"),
        "bulk_sha256": meta.get("sha256"),
        "audited_at": db.now_iso(),
        "expected": len(expected),
        "missing_ids": len(missing_ids),
        "missing_variants": len(missing_variants),
        "inserted": inserted,
        "variants_added": variants_added,
        "pending_ids": len(pending_ids),
        "pending_variants": pending_variants,
        "errors": errors,
        "samples": {
            "missing_ids": [
                {
                    "scryfall_id": sid,
                    "set_code": (expected[sid]["card"].get("set") or "").lower(),
                    "collector_number": expected[sid]["card"].get("collector_number"),
                    "lang": expected[sid]["card"].get("lang"),
                }
                for sid in missing_ids[:20]
            ],
            "missing_variants": missing_variants[:20],
        },
    }

    db.set_meta(conn, "bulk_audit_at", result["audited_at"])
    db.set_meta(conn, "bulk_audit_type", BULK_TYPE)
    db.set_meta(conn, "bulk_audit_expected", str(result["expected"]))
    db.set_meta(conn, "bulk_audit_pending_ids", str(result["pending_ids"]))
    db.set_meta(conn, "bulk_audit_pending_variants", str(result["pending_variants"]))
    db.set_meta(conn, "bulk_audit_bulk_updated_at", str(result["bulk_updated_at"]))
    db.set_meta(conn, "bulk_audit_sha256", str(result["bulk_sha256"]))
    audit_path().parent.mkdir(parents=True, exist_ok=True)
    audit_path().write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


def audit_status(conn) -> dict:
    """Estado de la auditoria para el informe de cobertura."""
    at = db.get_meta(conn, "bulk_audit_at")
    return {
        "present": bool(at),
        "type": db.get_meta(conn, "bulk_audit_type"),
        "audited_at": at,
        "bulk_updated_at": db.get_meta(conn, "bulk_audit_bulk_updated_at"),
        "sha256": db.get_meta(conn, "bulk_audit_sha256"),
        "expected": int(db.get_meta(conn, "bulk_audit_expected") or 0),
        "pending_ids": int(db.get_meta(conn, "bulk_audit_pending_ids") or 0),
        "pending_variants": int(db.get_meta(conn, "bulk_audit_pending_variants") or 0),
        "meta": local_meta(),
    }
