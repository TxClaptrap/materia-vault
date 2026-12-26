# SPDX-License-Identifier: MIT
"""Compartir la coleccion (ficha HTML autocontenida) y comparar con un amigo.

- `build_share_html(conn, scope)` genera un HTML con CSS inline, sin JavaScript
  ni recursos externos: se puede abrir en cualquier movil o enviar por correo.
- `compare_csv(conn, text)` resuelve el CSV de otra persona contra el catalogo
  SIN tocar la coleccion y devuelve que tiene esa persona y tu no, que tienes tu
  y no tiene, y cuantas coinciden. Opcionalmente guarda el resultado como lista.
"""

from __future__ import annotations

import html
from datetime import datetime
from urllib.parse import quote

from . import groups, lists, transfer

GROUP_KEY_SQL = groups.GROUP_KEY_SQL


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def _money(value) -> str:
    if value is None:
        return "N/D"
    return f"{float(value):.2f} €"


# --------------------------------------------------------------------------
# Ficha para compartir
# --------------------------------------------------------------------------
_COLLECTION_ROWS_SQL = f"""
    WITH grp AS (
        SELECT {GROUP_KEY_SQL} AS gk, SUM(ci.quantity) AS q
        FROM collection_items ci
        JOIN variants v ON v.id = ci.variant_id
        JOIN printings p ON p.scryfall_id = v.scryfall_id
        WHERE ci.counts_as_owned = 1
        GROUP BY gk
    )
    SELECT p.name AS name, p.set_code AS set_code,
           p.collector_number AS collector_number, p.rarity AS rarity,
           v.finish AS finish, SUM(ci.quantity) AS qty,
           MIN(v.price_eur) AS price, grp.q AS group_qty
    FROM collection_items ci
    JOIN variants v ON v.id = ci.variant_id
    JOIN printings p ON p.scryfall_id = v.scryfall_id
    JOIN grp ON grp.gk = {GROUP_KEY_SQL}
    WHERE ci.counts_as_owned = 1
    GROUP BY {GROUP_KEY_SQL}, v.finish
    ORDER BY p.name COLLATE NOCASE, p.set_code, p.collector_number_sort
"""


def _share_rows(conn, scope: str) -> dict:
    scope = (scope or "collection").lower()
    if scope == "missing":
        rows = []
        page = 1
        while True:
            data = groups.missing_groups(conn, page=page, per_page=300)
            for item in data["items"]:
                for finish in item.get("finishes") or []:
                    if not finish.get("missing"):
                        continue
                    rows.append(
                        {
                            "name": item["name"],
                            "set_code": item["set_code"],
                            "collector_number": item.get("collector_number"),
                            "rarity": item.get("rarity"),
                            "finish": finish["finish"],
                            "qty": max(1, 1 - int(finish.get("owned") or 0)),
                            "price": finish.get("price"),
                        }
                    )
            if page * 300 >= data["total"]:
                break
            page += 1
        title = "Cartas que me faltan"
        noun = "faltan"
    else:
        rows = [dict(r) for r in conn.execute(_COLLECTION_ROWS_SQL).fetchall()]
        if scope == "repeated":
            rows = [r for r in rows if int(r.get("group_qty") or 0) > 1]
            title = "Cartas repetidas"
            noun = "repetidas"
        else:
            title = "Mi colección"
            noun = "en la colección"
    units = sum(int(r.get("qty") or 0) for r in rows)
    value = sum(
        float(r["price"] or 0) * int(r.get("qty") or 0)
        for r in rows
        if r.get("price") is not None
    )
    return {"scope": scope, "title": title, "noun": noun, "rows": rows,
            "units": units, "value": round(value, 2), "groups": len(rows)}


_SHARE_CSS = """
:root{color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;background:#0c0c10;color:#f2f2f7;font-family:system-ui,-apple-system,"Segoe UI",sans-serif;line-height:1.45}
main{max-width:860px;margin:0 auto;padding:20px 16px 48px}
h1{font-size:22px;margin:0 0 4px}
.sub{color:#9c9cab;font-size:13px;margin:0 0 16px}
.stats{display:flex;gap:10px;flex-wrap:wrap;margin:0 0 18px}
.stat{background:#17171d;border:1px solid #26262f;border-radius:12px;padding:10px 14px;min-width:120px}
.stat b{display:block;font-size:20px}
.stat span{color:#9c9cab;font-size:12px;text-transform:uppercase;letter-spacing:.5px}
table{width:100%;border-collapse:collapse;font-size:14px;background:#121217;border:1px solid #26262f;border-radius:12px;overflow:hidden}
th,td{padding:8px 10px;text-align:left;border-bottom:1px solid #1e1e26}
th{color:#9c9cab;font-size:11px;text-transform:uppercase;letter-spacing:.6px}
td.num,th.num{text-align:right;white-space:nowrap}
tr:last-child td{border-bottom:none}
.tag{display:inline-block;font-size:11px;padding:1px 7px;border-radius:999px;border:1px solid #2c2c37;color:#c9c9d6;background:#1b1b22}
td.price{color:#4ade80;font-weight:600}
td.price.nd{color:#fbbf24;font-weight:500}
footer{color:#8d8d9c;font-size:12px;margin-top:18px}
@media (max-width:520px){
  h1{font-size:19px}
  th,td{padding:7px 7px;font-size:13px}
  th.col-set,td.col-set{display:none}
  .stat{flex:1 1 40%;min-width:0}
  .stat b{font-size:17px}
}
"""


def build_share_html(conn, scope: str = "collection", title: str | None = None) -> str:
    data = _share_rows(conn, scope)
    heading = title or data["title"]
    generated = datetime.now().strftime("%d/%m/%Y %H:%M")
    rows_html = []
    for row in data["rows"]:
        finish = row.get("finish") or ""
        tag_class = "tag foil" if finish == "foil" else "tag"
        price = row.get("price")
        price_html = (
            f'<td class="price nd">N/D</td>'
            if price is None
            else f'<td class="price">{float(price):.2f} €</td>'
        )
        rows_html.append(
            "<tr>"
            f"<td>{_esc(row.get('name'))}</td>"
            f'<td class="col-set">{_esc(str(row.get("set_code") or "").upper())}</td>'
            f'<td class="num">{_esc(row.get("collector_number"))}</td>'
            f'<td><span class="{tag_class}">{_esc(finish)}</span></td>'
            f'<td class="num">{int(row.get("qty") or 0)}</td>'
            f"{price_html}"
            "</tr>"
        )
    rows_block = "".join(rows_html) or (
        '<tr><td colspan="6">No hay cartas que mostrar.</td></tr>'
    )
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(heading)} · FF-MTG</title>
<style>{_SHARE_CSS}</style>
</head>
<body>
<main>
  <h1>{_esc(heading)}</h1>
  <p class="sub">Final Fantasy MTG · generado el {_esc(generated)}</p>
  <div class="stats">
    <div class="stat"><span>Cartas {_esc(data["noun"])}</span><b>{data["units"]}</b></div>
    <div class="stat"><span>Líneas</span><b>{data["groups"]}</b></div>
    <div class="stat"><span>Valor estimado</span><b>{data["value"]:.2f} €</b></div>
  </div>
  <table>
    <thead>
      <tr><th>Nombre</th><th class="col-set">Set</th><th class="num">Nº</th>
      <th>Acabado</th><th class="num">Cant.</th><th class="num">Precio</th></tr>
    </thead>
    <tbody>{rows_block}</tbody>
  </table>
  <footer>Precios Cardmarket EUR vía Scryfall (estimación diaria, no tiempo real).
  Ficha autocontenida: no necesita conexión ni JavaScript.</footer>
</main>
</body>
</html>
"""


# --------------------------------------------------------------------------
# Comparar con un amigo
# --------------------------------------------------------------------------
def _key(conn, variant_id: int) -> tuple[str, str] | None:
    row = conn.execute(
        f"""SELECT {GROUP_KEY_SQL} AS gk, v.finish AS finish
            FROM variants v JOIN printings p ON p.scryfall_id = v.scryfall_id
            WHERE v.id = ?""",
        (variant_id,),
    ).fetchone()
    return (row["gk"], row["finish"]) if row else None


def _my_keys(conn) -> dict[tuple[str, str], int]:
    rows = conn.execute(
        f"""SELECT {GROUP_KEY_SQL} AS gk, v.finish AS finish,
                   SUM(ci.quantity) AS qty
            FROM collection_items ci
            JOIN variants v ON v.id = ci.variant_id
            JOIN printings p ON p.scryfall_id = v.scryfall_id
            WHERE ci.counts_as_owned = 1
            GROUP BY gk, finish"""
    ).fetchall()
    return {(r["gk"], r["finish"]): int(r["qty"] or 0) for r in rows}


def _card_info(conn, gk: str, finish: str) -> dict:
    row = conn.execute(
        f"""SELECT MIN(p.name) AS name, MIN(p.set_code) AS set_code,
                   MIN(p.collector_number) AS collector_number,
                   MIN(p.rarity) AS rarity, MIN(v.price_eur) AS price,
                   MIN(p.image_small) AS image_small
            FROM variants v JOIN printings p ON p.scryfall_id = v.scryfall_id
            WHERE {GROUP_KEY_SQL} = ? AND v.finish = ?""",
        (gk, finish),
    ).fetchone()
    data = dict(row) if row else {}
    return {
        "group_key": gk,
        "finish": finish,
        "name": data.get("name"),
        "set_code": data.get("set_code"),
        "collector_number": data.get("collector_number"),
        "rarity": data.get("rarity"),
        "price": data.get("price"),
        "image_small": data.get("image_small"),
    }


def _pick_variant_for_list(conn, gk: str, finish: str) -> int | None:
    row = conn.execute(
        f"""SELECT v.id AS id
            FROM variants v JOIN printings p ON p.scryfall_id = v.scryfall_id
            WHERE {GROUP_KEY_SQL} = ? AND v.finish = ?
            ORDER BY CASE v.language WHEN 'en' THEN 0 ELSE 1 END, v.language
            LIMIT 1""",
        (gk, finish),
    ).fetchone()
    return int(row["id"]) if row else None


def compare_csv(conn, text: str, save_list: str | None = None) -> dict:
    """Compara un CSV (de cualquier formato aceptado) con tu coleccion.

    No modifica tu coleccion. Si `save_list` trae nombre, guarda las cartas que
    la otra persona tiene y tu no como lista personalizada.
    """
    rows, header_errors = transfer.parse_csv_rows(
        text,
        required_any={
            "scryfall_id", "candidate_id", "set_code", "collector_number", "cardmarket_id",
        },
    )
    result = {
        "rows": len(rows),
        "friend_units": 0,
        "my_units": sum(_my_keys(conn).values()),
        "matched": 0,
        "matched_units": 0,
        "friend_only": [],
        "mine_only": [],
        "skipped": 0,
        "error_count": len(header_errors),
        "errors": list(header_errors),
        "saved_list": None,
    }
    if header_errors:
        return result

    cache: dict = {}
    friend: dict[tuple[str, str], int] = {}
    for index, row in enumerate(rows, start=2):
        variant_id, error, rejection = transfer._validate_row(conn, row, cache)
        if error or rejection:
            result["skipped"] += 1
            result["error_count"] += 1
            if len(result["errors"]) < 20:
                result["errors"].append(f"fila {index}: {error or 'no es Final Fantasy'}")
            continue
        key = _key(conn, variant_id)
        if not key:
            continue
        friend[key] = friend.get(key, 0) + max(1, transfer._int(row.get("quantity"), 1))

    mine = _my_keys(conn)
    result["friend_units"] = sum(friend.values())
    friend_only_keys = sorted(set(friend) - set(mine))
    mine_only_keys = sorted(set(mine) - set(friend))
    both = set(friend) & set(mine)
    for gk, finish in friend_only_keys:
        item = _card_info(conn, gk, finish)
        item["qty"] = friend[(gk, finish)]
        result["friend_only"].append(item)
    for gk, finish in mine_only_keys:
        item = _card_info(conn, gk, finish)
        item["qty"] = mine[(gk, finish)]
        result["mine_only"].append(item)
    for keys in (result["friend_only"], result["mine_only"]):
        keys.sort(key=lambda i: ((i.get("name") or "").lower(), i.get("set_code") or ""))
    result["matched"] = len(both)
    result["matched_units"] = sum(min(friend[k], mine[k]) for k in both)

    name = (save_list or "").strip()
    if name and result["friend_only"]:
        existing = conn.execute(
            "SELECT id FROM custom_lists WHERE name = ? COLLATE NOCASE", (name,)
        ).fetchone()
        target = (
            {"id": int(existing["id"]), "name": name}
            if existing
            else lists.create_list(conn, name)
        )
        added = 0
        for item in result["friend_only"]:
            variant_id = _pick_variant_for_list(conn, item["group_key"], item["finish"])
            if not variant_id:
                continue
            lists.add_item(conn, int(target["id"]), variant_id, quantity=item["qty"] or 1)
            added += 1
        result["saved_list"] = {
            "id": int(target["id"]),
            "name": target["name"],
            "items": added,
        }
    return result


def share_filename(scope: str) -> str:
    scope = (scope or "collection").lower()
    base = {"missing": "faltantes", "repeated": "repetidas"}.get(scope, "coleccion")
    return f"ff-mtg-{base}.html"
