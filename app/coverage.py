# SPDX-License-Identifier: MIT
"""Informe de cobertura del catalogo.

Responde a la pregunta incomoda: *¿de verdad esta completo el catalogo?* y no
declara nada fiable mientras queden sets sin sincronizar, candidatas sin curar,
IDs del CSV sin resolver o errores de red en la ultima sincronizacion.
"""

from __future__ import annotations

import copy
import json
import threading
from datetime import datetime

from . import bulk, collection, db

#: Huella barata (solo indices / tablas pequeñas) del estado que lee la cobertura.
#: Si cambia cualquier cosa que la cobertura muestre, la huella cambia y se
#: recalcula. No toca la tabla `printings` (ancha por raw_json): usa
#: `idx_printings_flags` y el indice unico de `variants`.
_FINGERPRINT_SQL = """
SELECT
  (SELECT COUNT(*) FROM printings),
  (SELECT COUNT(*) || ':' || COALESCE(SUM(is_stub), 0) || ':'
          || COALESCE(SUM(is_art_series), 0) || ':' || COALESCE(SUM(is_token), 0)
          || ':' || COALESCE(SUM(is_emblem), 0)
     FROM printings),
  (SELECT COALESCE(GROUP_CONCAT(k || '=' || n, ';'), '')
     FROM (SELECT COALESCE(inclusion_source, '') AS k, COUNT(*) AS n
             FROM printings GROUP BY 1 ORDER BY 1)),
  (SELECT COUNT(*) FROM variants),
  (SELECT COUNT(*) || ':' || COALESCE(SUM(quantity), 0) || ':'
          || COALESCE(SUM(counts_as_owned), 0)
     FROM collection_items),
  (SELECT COUNT(*) || ':' || COALESCE(SUM(status = 'included'), 0) || ':'
          || COALESCE(SUM(status = 'pending'), 0)
     FROM catalog_inclusion),
  (SELECT COUNT(*) || ':' || COALESCE(SUM(status = 'pending'), 0)
     FROM catalog_candidate),
  (SELECT COUNT(*) || ':' || COALESCE(SUM(synced_at IS NOT NULL), 0) FROM sets),
  (SELECT COALESCE(status, '') || '|' || COALESCE(finished_at, '')
     FROM sync_log ORDER BY id DESC LIMIT 1),
  (SELECT COALESCE(GROUP_CONCAT(key || '=' || COALESCE(value, ''), ';'), '')
     FROM (SELECT key, value FROM meta
            WHERE key LIKE 'bulk_audit%' OR key LIKE 'api_review%'
               OR key LIKE 'group_count:%'
            ORDER BY key))
"""

#: Una entrada por ruta de BD: `{path: (huella, cobertura)}`.
_COVERAGE_CACHE: dict[str, tuple[tuple, dict]] = {}
_CACHE_LOCK = threading.Lock()


def data_fingerprint(conn) -> tuple:
    """Huella del estado del que depende `build_coverage`."""
    row = conn.execute(_FINGERPRINT_SQL).fetchone()
    return tuple(row)


def clear_cache() -> None:
    with _CACHE_LOCK:
        _COVERAGE_CACHE.clear()

#: Origenes de inclusion que se muestran en el desglose.
SOURCE_LABELS = {
    "set": "set directo",
    "group": "grupo (g:fin or g:fic)",
    "promo_types": "promo_types ff*",
    "name_match": "nombre/flavor_name",
    "manual": "manual",
    "collection": "importado del CSV",
}


def _rows(conn, sql: str, params: dict | None = None) -> list[dict]:
    return db.rows_to_dicts(conn.execute(sql, params or {}).fetchall())


def _last_catalog_log(conn) -> dict | None:
    row = conn.execute(
        "SELECT * FROM sync_log WHERE kind='catalog' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return dict(row) if row else None


def _log_errors(log: dict | None) -> list[str]:
    if not log or not log.get("detail"):
        return []
    try:
        detail = json.loads(log["detail"])
    except (TypeError, json.JSONDecodeError):
        return []
    return list(detail.get("errors") or [])


def collection_resolution(conn) -> dict:
    """Estado de los Scryfall IDs que vienen del CSV real."""
    ids = _rows(
        conn,
        """SELECT DISTINCT p.scryfall_id, p.is_stub, p.set_code, p.name
           FROM printings p
           WHERE p.scryfall_id IN (
               SELECT v.scryfall_id FROM variants v
               JOIN collection_items ci ON ci.variant_id = v.id
           )""",
    )
    total = len(ids)
    unresolved = [r for r in ids if r["is_stub"]]
    resolved = [r for r in ids if not r["is_stub"]]

    in_catalog = _rows(
        conn,
        f"""SELECT DISTINCT p.scryfall_id FROM printings p
            WHERE p.scryfall_id IN (
                SELECT v.scryfall_id FROM variants v
                JOIN collection_items ci ON ci.variant_id = v.id
            ) AND {collection.CATALOG_SCOPE_SQL}""",
    )
    in_catalog_ids = {r["scryfall_id"] for r in in_catalog}
    not_in_catalog = [
        r for r in resolved if r["scryfall_id"] not in in_catalog_ids
    ]
    return {
        "total_ids": total,
        "resolved": len(resolved),
        "unresolved": len(unresolved),
        "in_catalog": len(in_catalog_ids),
        "resolved_not_in_catalog": len(not_in_catalog),
        "unresolved_examples": [r["name"] for r in unresolved[:10]],
        "not_in_catalog_examples": [
            f"{r['name']} ({r['set_code']})" for r in not_in_catalog[:10]
        ],
    }


def build_coverage(conn, use_cache: bool = True) -> dict:
    """Foto completa del estado del catalogo y de la coleccion.

    Cache en memoria por conexion/BD validada por `data_fingerprint`: si cambia
    algo (importar, resetear, ignorar, sincronizar...) la huella cambia y se
    recalcula. La cache devuelve una copia para que nadie la modifique.
    """
    key = None
    if use_cache:
        path = db.database_path(conn)
        if path is not None:
            fp = data_fingerprint(conn)
            key = str(path)
            with _CACHE_LOCK:
                cached = _COVERAGE_CACHE.get(key)
            if cached is not None and cached[0] == fp:
                fresh = copy.deepcopy(cached[1])
                fresh["generated_at"] = db.now_iso()
                return fresh
    data = _build_coverage_uncached(conn)
    if key is not None:
        with _CACHE_LOCK:
            if len(_COVERAGE_CACHE) > 16 and key not in _COVERAGE_CACHE:
                _COVERAGE_CACHE.clear()
            _COVERAGE_CACHE[key] = (fp, data)
        return copy.deepcopy(data)
    return data


def _build_coverage_uncached(conn) -> dict:
    """Foto completa del estado del catalogo y de la coleccion."""
    by_set = _rows(
        conn,
        """SELECT p.set_code,
                  COALESCE(MAX(s.name), MAX(p.set_name)) AS set_name,
                  COUNT(*) AS printings,
                  COUNT(DISTINCT p.lang) AS languages,
                  SUM(CASE WHEN p.is_art_series=1 THEN 1 ELSE 0 END) AS art_cards,
                  SUM(CASE WHEN p.is_token=1 THEN 1 ELSE 0 END) AS tokens,
                  SUM(CASE WHEN p.is_emblem=1 THEN 1 ELSE 0 END) AS emblems,
                  SUM(CASE WHEN p.inclusion_source='set' THEN 1 ELSE 0 END) AS by_set,
                  SUM(CASE WHEN p.inclusion_source='group' THEN 1 ELSE 0 END) AS by_group,
                  SUM(CASE WHEN p.inclusion_source='promo_types' THEN 1 ELSE 0 END) AS by_promo,
                  SUM(CASE WHEN p.inclusion_source='manual' THEN 1 ELSE 0 END) AS by_manual,
                  SUM(CASE WHEN p.inclusion_source IS NULL THEN 1 ELSE 0 END) AS unknown
           FROM printings p
           LEFT JOIN sets s ON s.code = p.set_code
           WHERE p.is_stub = 0
           GROUP BY p.set_code
           ORDER BY p.set_code""",
    )
    variants_by_set = {
        r["set_code"]: r["variants"]
        for r in _rows(
            conn,
            """SELECT p.set_code, COUNT(v.id) AS variants
               FROM variants v JOIN printings p ON p.scryfall_id = v.scryfall_id
               WHERE p.is_stub = 0
               GROUP BY p.set_code""",
        )
    }
    for row in by_set:
        row["variants"] = variants_by_set.get(row["set_code"], 0)

    by_language = _rows(
        conn,
        """SELECT p.lang AS language,
                  COUNT(DISTINCT p.scryfall_id) AS printings,
                  COUNT(v.id) AS variants
           FROM printings p
           LEFT JOIN variants v ON v.scryfall_id = p.scryfall_id
           WHERE p.is_stub = 0
           GROUP BY p.lang
           ORDER BY printings DESC""",
    )

    by_source = _rows(
        conn,
        """SELECT COALESCE(inclusion_source, 'desconocido') AS source,
                  COUNT(*) AS printings
           FROM printings WHERE is_stub = 0
           GROUP BY COALESCE(inclusion_source, 'desconocido')
           ORDER BY printings DESC""",
    )
    for row in by_source:
        row["label"] = SOURCE_LABELS.get(row["source"], row["source"])

    inclusion_status = _rows(
        conn,
        """SELECT scope, status, COUNT(*) AS n
           FROM catalog_inclusion
           GROUP BY scope, status
           ORDER BY scope, status""",
    )

    candidates = _rows(
        conn,
        """SELECT status, set_code, COUNT(*) AS n
           FROM catalog_candidate
           GROUP BY status, set_code
           ORDER BY set_code""",
    )
    candidates_pending = sum(r["n"] for r in candidates if r["status"] == "pending")

    included_sets = [
        r["set_code"]
        for r in _rows(
            conn,
            "SELECT set_code FROM catalog_inclusion WHERE scope='set' AND status='included' ORDER BY set_code",
        )
    ]
    pending_sets = [
        r["set_code"]
        for r in _rows(
            conn,
            "SELECT set_code FROM catalog_inclusion WHERE scope='set' AND status='pending' ORDER BY set_code",
        )
    ]
    synced_sets = [
        r["code"]
        for r in _rows(
            conn,
            """SELECT code FROM sets WHERE synced_at IS NOT NULL
               AND code IN (SELECT set_code FROM catalog_inclusion
                            WHERE scope='set' AND status='included')
               ORDER BY code""",
        )
    ]

    group_totals = {}
    for row in _rows(conn, "SELECT key, value FROM meta WHERE key LIKE 'group_count:%'"):
        group_totals[row["key"].split(":", 1)[1]] = int(row["value"] or 0)

    last_log = _last_catalog_log(conn)
    errors = _log_errors(last_log)
    resolution = collection_resolution(conn)
    audit = bulk.audit_status(conn)
    api_review_at = db.get_meta(conn, "api_review_at")

    # Sets genericos: NO son sets FF completos, son sets con seleccion por carta.
    generic_sets = [
        {
            "code": code,
            "kind": "generic",
            "note": "set genérico: entra solo por carta (promo_types ff, regla curada o decisión manual)",
        }
        for code in pending_sets
    ]

    totals = _rows(
        conn,
        """SELECT COUNT(*) AS printings,
                  SUM(CASE WHEN is_art_series=1 THEN 1 ELSE 0 END) AS art_cards,
                  SUM(CASE WHEN is_token=1 THEN 1 ELSE 0 END) AS tokens,
                  SUM(CASE WHEN is_emblem=1 THEN 1 ELSE 0 END) AS emblems
           FROM printings WHERE is_stub = 0""",
    )[0]
    totals["variants"] = conn.execute(
        """SELECT COUNT(*) AS n FROM variants v
           JOIN printings p ON p.scryfall_id = v.scryfall_id
           WHERE p.is_stub = 0"""
    ).fetchone()["n"]

    reasons: list[str] = []
    missing_sets = [s for s in included_sets if s not in synced_sets]
    if missing_sets:
        reasons.append(f"sets incluidos sin sincronizar: {', '.join(missing_sets)}")
    if errors:
        reasons.append(f"{len(errors)} error(es) en la última sincronización")
    if candidates_pending:
        reasons.append(f"{candidates_pending} candidata(s) sin curar")
    if resolution["unresolved"]:
        reasons.append(
            f"{resolution['unresolved']} Scryfall ID(s) del CSV sin resolver en el catálogo"
        )
    # La auditoria completa contra all_cards es obligatoria para declarar fiabilidad.
    if not audit["present"]:
        reasons.append("auditoría all_cards no ejecutada")
    elif audit["type"] != "all_cards":
        reasons.append(f"auditoría hecha con '{audit['type']}', no con all_cards")
    else:
        if audit["pending_ids"]:
            reasons.append(
                f"{audit['pending_ids']} impresión(es) esperadas por all_cards que faltan en la BD"
            )
        if audit["pending_variants"]:
            reasons.append(
                f"{audit['pending_variants']} variante(s) (acabado) que faltan en la BD"
            )

    return {
        "generated_at": db.now_iso(),
        "totals": totals,
        "by_set": by_set,
        "by_language": by_language,
        "by_source": by_source,
        "inclusion_status": inclusion_status,
        "candidates": candidates,
        "candidates_pending": candidates_pending,
        "included_sets": included_sets,
        "pending_sets": pending_sets,
        "generic_sets": generic_sets,
        "synced_sets": synced_sets,
        "group_totals": group_totals,
        "collection": resolution,
        "audit": audit,
        "api_review_at": api_review_at,
        "last_sync": {
            "started_at": last_log["started_at"] if last_log else None,
            "finished_at": last_log["finished_at"] if last_log else None,
            "status": last_log["status"] if last_log else None,
            "message": last_log["message"] if last_log else None,
            "errors": errors,
        },
        "reliable": not reasons,
        "unreliable_reasons": reasons,
    }


def render_markdown(coverage: dict) -> str:
    """Informe legible para docs/coverage.md."""
    t = coverage["totals"]
    lines: list[str] = []
    add = lines.append

    add("# Informe de cobertura del catálogo FF-MTG")
    add("")
    add(f"Generado: `{coverage['generated_at']}`")
    add("")
    verdict = "FIABLE" if coverage["reliable"] else "NO FIABLE"
    add(f"**Veredicto: {verdict}**")
    if coverage["unreliable_reasons"]:
        add("")
        add("Motivos:")
        for reason in coverage["unreliable_reasons"]:
            add(f"- {reason}")
    add("")

    add("## Totales")
    add("")
    add("| Métrica | Valor |")
    add("| --- | ---: |")
    add(f"| Impresiones (no provisionales) | {t['printings']} |")
    add(f"| Variantes (acabado × idioma) | {t['variants']} |")
    add(f"| Art cards | {t['art_cards']} |")
    add(f"| Tokens | {t['tokens']} |")
    add(f"| Emblemas | {t['emblems']} |")
    add("")

    add("## Por set")
    add("")
    add("| Set | Nombre | Impresiones | Variantes | Idiomas | Art | Tokens | Emblemas | set | grupo | promo | manual |")
    add("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for row in coverage["by_set"]:
        add(
            f"| {row['set_code']} | {row['set_name'] or ''} | {row['printings']} | "
            f"{row['variants']} | {row['languages']} | {row['art_cards']} | "
            f"{row['tokens']} | {row['emblems']} | {row['by_set']} | "
            f"{row['by_group']} | {row['by_promo']} | {row['by_manual']} |"
        )
    add("")

    add("## Por idioma")
    add("")
    add("| Idioma | Impresiones | Variantes |")
    add("| --- | ---: | ---: |")
    for row in coverage["by_language"]:
        add(f"| {row['language']} | {row['printings']} | {row['variants']} |")
    add("")

    add("## Origen de inclusión")
    add("")
    add("| Origen | Impresiones |")
    add("| --- | ---: |")
    for row in coverage["by_source"]:
        add(f"| {row['label']} | {row['printings']} |")
    add("")

    add("## Estado de las reglas de inclusión")
    add("")
    add("| Ámbito | Estado | N |")
    add("| --- | --- | ---: |")
    for row in coverage["inclusion_status"]:
        add(f"| {row['scope']} | {row['status']} | {row['n']} |")
    add("")

    add("## Candidatas a curar")
    add("")
    if coverage["candidates"]:
        add("| Set | Estado | N |")
        add("| --- | --- | ---: |")
        for row in coverage["candidates"]:
            add(f"| {row['set_code']} | {row['status']} | {row['n']} |")
    else:
        add("_Sin candidatas registradas._")
    add("")

    add("## Colección (Scryfall IDs del CSV)")
    add("")
    c = coverage["collection"]
    add(f"- IDs distintos en la colección: **{c['total_ids']}**")
    add(f"- Resueltos contra Scryfall: **{c['resolved']}**")
    add(f"- Sin resolver (provisionales): **{c['unresolved']}**")
    add(f"- Incluidos en el catálogo: **{c['in_catalog']}**")
    add(f"- Resueltos pero fuera del catálogo: **{c['resolved_not_in_catalog']}**")
    if c["unresolved_examples"]:
        add("")
        add(f"Sin resolver (ejemplos): {', '.join(c['unresolved_examples'])}")
    if c["not_in_catalog_examples"]:
        add("")
        add(f"Fuera del catálogo (ejemplos): {', '.join(c['not_in_catalog_examples'])}")
    add("")

    add("## Recuento de grupos de Scryfall")
    add("")
    if coverage["group_totals"]:
        add("| Consulta | total_cards |")
        add("| --- | ---: |")
        for query, total in coverage["group_totals"].items():
            add(f"| `{query}` | {total} |")
    else:
        add("_Sin datos: ejecuta una sincronización completa._")
    add("")

    add("## Auditoría all_cards")
    add("")
    audit = coverage.get("audit") or {}
    if audit.get("present"):
        add(f"- Tipo de bulk: `{audit.get('type')}`")
        add(f"- Bulk actualizado: `{audit.get('bulk_updated_at')}`")
        add(f"- Auditoría ejecutada: `{audit.get('audited_at')}`")
        add(f"- SHA-256 del bulk: `{audit.get('sha256')}`")
        add(f"- Impresiones esperadas: **{audit.get('expected')}**")
        add(f"- Impresiones pendientes: **{audit.get('pending_ids')}**")
        add(f"- Variantes (acabado) pendientes: **{audit.get('pending_variants')}**")
        if audit.get("pending_ids") or audit.get("pending_variants"):
            add("")
            add("> Hay diferencias pendientes: el catálogo NO se declara fiable.")
    else:
        add("_No ejecutada. Ejecuta `python -m app.cli audit-bulk`._")
    add("")
    if coverage.get("api_review_at"):
        add(f"Revisión de sets pequeños vía API: `{coverage['api_review_at']}`")
        add("")

    add("## Sets genéricos (selección por carta)")
    add("")
    generic = coverage.get("generic_sets") or []
    if generic:
        add("Estos sets **no** son producto Final Fantasy completo: se incluyen carta a carta.")
        add("")
        add("| Set | Tratamiento |")
        add("| --- | --- |")
        for item in generic:
            add(f"| {item['code']} | {item['note']} |")
    else:
        add("_Sin sets genéricos._")
    add("")

    add("## Última sincronización")
    add("")
    last = coverage["last_sync"]
    if last["started_at"]:
        add(f"- Inicio: `{last['started_at']}`")
        add(f"- Fin: `{last['finished_at']}`")
        add(f"- Estado: `{last['status']}`")
        add(f"- Mensaje: {last['message']}")
        if last["errors"]:
            add("")
            add("Errores de red/API:")
            for err in last["errors"]:
                add(f"- {err}")
    else:
        add("_Sin sincronizaciones registradas._")
    add("")

    add("## Sets")
    add("")
    add(f"- Incluidos: {', '.join(coverage['included_sets']) or '—'}")
    add(f"- Sincronizados: {', '.join(coverage['synced_sets']) or '—'}")
    add(
        "- Genéricos (selección por carta, NO sets FF completos): "
        f"{', '.join(coverage['pending_sets']) or '—'}"
    )
    add("")
    add(
        "> Los precios son estimaciones diarias de Cardmarket vía Scryfall; "
        "no son tiempo real. Las art cards no cuentan como propiedad ni como faltantes."
    )
    add("")
    return "\n".join(lines)


def write_report(conn, path=None) -> str:
    """Genera docs/coverage.md y devuelve la ruta."""
    from . import config

    coverage = build_coverage(conn)
    markdown = render_markdown(coverage)
    target = path or (config.BASE_DIR / "docs" / "coverage.md")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(markdown, encoding="utf-8")
    return str(target)
