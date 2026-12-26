# SPDX-License-Identifier: MIT
"""Curacion de candidatas con evidencia y fuente.

Principio: **no se descarta nada "para que baje el contador"**. Cada decision
guarda el motivo, la fuente y la regla aplicada, y se exporta a
`docs/curation.csv` para que sea auditable.

Orden de decision (de mas fuerte a mas debil):

1. Numero en una **regla curada** con fuente oficial (MTG Wiki) -> incluida.
2. `promo_types` con prefijo `ff` -> incluida (normalmente ya lo estaba).
3. `flavor_name` que coincide con el catalogo FF -> incluida.
4. Regla de descarte documentada (p. ej. PMEI anterior a 2025) -> descartada.
5. `flavor_name` de otro Universes Beyond -> descartada con ese motivo.
6. Solo coincidencia de nombre -> descartada con ese motivo.

Si en el futuro falta informacion para decidir, la carta se queda `pending` y
aparece en el informe. No se fuerza el cero.
"""

from __future__ import annotations

import csv
import io
import json
import re

from . import catalog, config, db

WIKI_FF = "https://mtg.wiki/page/Final_Fantasy"
WIKI_SLD_2025 = "https://mtg.wiki/page/Secret_Lair_Drop_Series:_Summer_Superdrop_2025"

CURATED_FILE = config.CONFIG_DIR / "curated_inclusions.json"

EXPORT_COLUMNS = [
    "scryfall_id",
    "set_code",
    "collector_number",
    "name",
    "language",
    "decision",
    "evidence",
    "source",
    "rule_id",
    "decided_at",
]


# --------------------------------------------------------------------------
# Reglas
# --------------------------------------------------------------------------
def load_rules() -> dict:
    if not CURATED_FILE.exists():
        return {"rules": [], "dismiss_rules": []}
    data = json.loads(CURATED_FILE.read_text(encoding="utf-8"))
    data.setdefault("rules", [])
    data.setdefault("dismiss_rules", [])
    return data


def expand_numbers(specs: list[str]) -> list[str]:
    """['909', '1858-1872'] -> ['909', '1858', ..., '1872']."""
    out: list[str] = []
    for spec in specs:
        text = str(spec).strip()
        match = re.fullmatch(r"(\d+)\s*-\s*(\d+)", text)
        if match:
            start, end = int(match.group(1)), int(match.group(2))
            out.extend(str(n) for n in range(start, end + 1))
        else:
            out.append(text)
    return out


def build_queries(set_code: str, numbers: list[str]) -> list[str]:
    """Consultas eficientes: rangos contiguos con cn>= / cn<=."""
    numeric = sorted({int(n) for n in numbers if str(n).isdigit()})
    other = [n for n in numbers if not str(n).isdigit()]
    queries: list[str] = []
    if numeric:
        start = prev = numeric[0]
        for value in numeric[1:]:
            if value == prev + 1:
                prev = value
                continue
            queries.append(_range_query(set_code, start, prev))
            start = prev = value
        queries.append(_range_query(set_code, start, prev))
    for number in other:
        queries.append(f"set:{set_code} cn:{number}")
    return queries


def _range_query(set_code: str, start: int, end: int) -> str:
    if start == end:
        return f"set:{set_code} cn:{start}"
    return f"set:{set_code} cn>={start} cn<={end}"


def curated_index(rules: dict | None = None) -> dict[tuple[str, str], dict]:
    """{(set, numero): regla} para decidir rapido."""
    rules = rules or load_rules()
    index: dict[tuple[str, str], dict] = {}
    for rule in rules.get("rules", []):
        for number in expand_numbers(rule.get("numbers", [])):
            index[(rule["set"].lower(), str(number))] = rule
    return index


# --------------------------------------------------------------------------
# Decisiones
# --------------------------------------------------------------------------
def record_decision(
    conn,
    scryfall_id: str,
    set_code: str | None,
    collector_number: str | None,
    name: str | None,
    language: str | None,
    decision: str,
    evidence: str,
    source: str,
    rule_id: str | None = None,
    decided_by: str = "auto",
) -> None:
    now = db.now_iso()
    conn.execute(
        """INSERT INTO curation_decision
               (scryfall_id, set_code, collector_number, name, language, decision,
                evidence, source, rule_id, decided_by, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(scryfall_id) DO UPDATE SET
               decision=excluded.decision, evidence=excluded.evidence,
               source=excluded.source, rule_id=excluded.rule_id,
               decided_by=excluded.decided_by, updated_at=excluded.updated_at
           WHERE curation_decision.rule_id IS NULL OR excluded.rule_id IS NOT NULL""",
        (
            scryfall_id,
            (set_code or "").lower() or None,
            str(collector_number) if collector_number is not None else None,
            name,
            language,
            decision,
            evidence,
            source,
            rule_id,
            decided_by,
            now,
            now,
        ),
    )


def _number_year(collector_number: str | None) -> int | None:
    match = re.match(r"(\d{4})-", str(collector_number or ""))
    return int(match.group(1)) if match else None


def decide_candidate(
    candidate: dict,
    curated: dict[tuple[str, str], dict],
    flavor_terms: set[str],
    dismiss_rules: list[dict] | None = None,
) -> tuple[str, str, str, str | None]:
    """Devuelve (decision, evidence, source, rule_id)."""
    set_code = (candidate.get("set_code") or "").lower()
    number = str(candidate.get("collector_number") or "").strip()

    rule = curated.get((set_code, number))
    if rule:
        return "included", rule["evidence"], rule["source"], rule["id"]

    flavor = catalog.normalize_term(candidate.get("flavor_name"))
    if flavor and flavor in flavor_terms:
        return (
            "included",
            f"flavor_name '{candidate['flavor_name']}' coincide con el catalogo FF",
            "scryfall:flavor_name",
            None,
        )

    for dismiss in dismiss_rules or []:
        if dismiss.get("set") != set_code:
            continue
        threshold = dismiss.get("number_year_before")
        year = _number_year(number)
        if threshold is not None and year is not None and year < int(threshold):
            return "dismissed", dismiss["evidence"], dismiss["source"], dismiss["id"]

    if candidate.get("flavor_name"):
        return (
            "dismissed",
            f"flavor_name '{candidate['flavor_name']}' no pertenece al catalogo FF "
            "(otro Universes Beyond); sin promo_types ff ni numero en listas oficiales",
            "analisis:flavor_name_no_ff",
            None,
        )

    return (
        "dismissed",
        "solo coincidencia de nombre con una carta FF: sin promo_types ff, "
        "sin flavor_name FF y sin numero en listas oficiales",
        "analisis:solo_nombre",
        None,
    )


# --------------------------------------------------------------------------
# Aplicacion
# --------------------------------------------------------------------------
def apply_curated_rules(conn, client, progress=None, rules: dict | None = None) -> dict:
    """Incluye todas las impresiones (idiomas y acabados) de los numeros curados."""
    rules = rules or load_rules()
    stats = {"rules": 0, "cards": 0, "included": 0, "errors": []}
    for rule in rules.get("rules", []):
        set_code = rule["set"].lower()
        numbers = set(expand_numbers(rule.get("numbers", [])))
        if not numbers:
            continue
        stats["rules"] += 1
        for query in build_queries(set_code, sorted(numbers)):
            if progress:
                progress(f"Regla {rule['id']}: {query}", stats)
            try:
                for card in client.search(query):
                    if str(card.get("collector_number")) not in numbers:
                        continue
                    catalog.upsert_printing(conn, card, inclusion_source="curated")
                    catalog.record_card_inclusion(
                        conn,
                        card["id"],
                        "included",
                        f"regla curada {rule['id']}: {rule['evidence']}",
                        rule["source"],
                        auto=False,
                        decided_by=f"curated:{rule['id']}",
                    )
                    record_decision(
                        conn,
                        card["id"],
                        card.get("set"),
                        card.get("collector_number"),
                        card.get("name"),
                        card.get("lang"),
                        "included",
                        rule["evidence"],
                        rule["source"],
                        rule["id"],
                        decided_by=f"curated:{rule['id']}",
                    )
                    stats["cards"] += 1
                    stats["included"] += 1
            except Exception as exc:
                stats["errors"].append(f"{rule['id']} [{query}]: {exc}")
    return stats


def curate_candidates(conn, client=None, progress=None, rules: dict | None = None) -> dict:
    """Decide sobre todas las candidatas pendientes y guarda la evidencia."""
    rules = rules or load_rules()
    curated = curated_index(rules)
    dismiss_rules = rules.get("dismiss_rules", [])
    flavor_terms, _ = catalog.build_ff_terms(conn)

    stats = {"included": 0, "dismissed": 0, "pending": 0, "errors": []}
    candidates = catalog.list_candidates(conn, status="pending", limit=100000)
    for candidate in candidates:
        if progress:
            progress(f"Curando {candidate['set_code']} {candidate['collector_number']}", stats)
        decision, evidence, source, rule_id = decide_candidate(
            candidate, curated, flavor_terms, dismiss_rules
        )
        record_decision(
            conn,
            candidate["scryfall_id"],
            candidate["set_code"],
            candidate["collector_number"],
            candidate["name"],
            candidate["lang"],
            decision,
            evidence,
            source,
            rule_id,
            decided_by="curation",
        )
        if decision == "included":
            try:
                if client is not None:
                    catalog.promote_candidate(conn, candidate["id"], client=client)
                else:
                    catalog.record_card_inclusion(
                        conn,
                        candidate["scryfall_id"],
                        "included",
                        f"curada: {evidence}",
                        source,
                        auto=False,
                        decided_by="curation",
                    )
                    conn.execute(
                        "UPDATE catalog_candidate SET status='promoted', updated_at=? WHERE id=?",
                        (db.now_iso(), candidate["id"]),
                    )
                stats["included"] += 1
            except Exception as exc:
                stats["errors"].append(
                    f"{candidate['set_code']} {candidate['collector_number']}: {exc}"
                )
                stats["pending"] += 1
        elif decision == "dismissed":
            catalog.dismiss_candidate(conn, candidate["id"])
            stats["dismissed"] += 1
        else:
            stats["pending"] += 1
    return stats


# --------------------------------------------------------------------------
# Exportacion
# --------------------------------------------------------------------------
def export_csv(conn, path=None, status: str | None = None) -> str:
    """Escribe docs/curation.csv y devuelve la ruta."""
    clauses, params = "", {}
    if status:
        clauses = " WHERE decision = :status"
        params["status"] = status
    rows = db.rows_to_dicts(
        conn.execute(
            f"""SELECT scryfall_id, set_code, collector_number, name, language,
                       decision, evidence, source, rule_id, updated_at AS decided_at
                FROM curation_decision{clauses}
                ORDER BY set_code, CAST(collector_number AS INTEGER), name""",
            params,
        ).fetchall()
    )
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=EXPORT_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)

    target = path or (config.BASE_DIR / "docs" / "curation.csv")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(buffer.getvalue(), encoding="utf-8-sig")
    return str(target)


def summary(conn) -> dict:
    rows = db.rows_to_dicts(
        conn.execute(
            """SELECT decision, COUNT(*) AS n FROM curation_decision
               GROUP BY decision ORDER BY decision"""
        ).fetchall()
    )
    by_set = db.rows_to_dicts(
        conn.execute(
            """SELECT set_code, decision, COUNT(*) AS n FROM curation_decision
               GROUP BY set_code, decision ORDER BY set_code, decision"""
        ).fetchall()
    )
    return {"totals": {r["decision"]: r["n"] for r in rows}, "by_set": by_set}
