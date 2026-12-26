# SPDX-License-Identifier: MIT
"""Interfaz de linea de comandos de ff-mtg.

Ejemplos:
    python -m app.cli init
    python -m app.cli import "ruta/al/coleccion.csv"
    python -m app.cli sync-catalog --sets tfin,tfic
    python -m app.cli sync-prices
    python -m app.cli serve --open
    python -m app.cli export-artcards
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import (
    artcards,
    backup,
    bulk,
    catalog,
    collection,
    config,
    coverage,
    curation,
    db,
    importer,
    prices,
)
from .scryfall import ScryfallClient
from .server import DEFAULT_CSV, serve


def _conn():
    config.ensure_dirs()
    conn = db.connect()
    db.init_db(conn)
    return conn


def cmd_init(args) -> int:
    conn = _conn()
    try:
        catalog.seed_inclusion(conn)
        stats = collection.summary(conn)
        print(json.dumps({"ok": True, "db": str(config.db_path()),
                          "catalog": stats["catalog"]}, indent=2, ensure_ascii=False))
        return 0
    finally:
        conn.close()


def cmd_import(args) -> int:
    path = Path(args.csv) if args.csv else DEFAULT_CSV
    if not path.exists():
        print(f"No existe el CSV: {path}", file=sys.stderr)
        return 2
    conn = _conn()
    try:
        stats = importer.import_csv(conn, path)
        moved = artcards.flag_artcard_ownership(conn)
        print(json.dumps({"import": stats, "artcards_moved": moved},
                         indent=2, ensure_ascii=False))
        return 0
    finally:
        conn.close()


def cmd_sync_catalog(args) -> int:
    conn = _conn()
    try:
        client = ScryfallClient(delay=float(config.load_settings()["request_delay"]))
        sets = [s.strip() for s in args.sets.split(",")] if args.sets else None
        stats = catalog.sync_catalog(
            conn,
            client,
            set_codes=sets,
            limit_per_set=args.limit,
            include_groups=not args.no_groups,
            include_watched=not args.no_watched,
            progress=lambda msg, st: print(f"  {msg} ({st['cards']} cartas)", flush=True),
        )
        moved = artcards.flag_artcard_ownership(conn)
        # Artes AFIN normales: su imagen sin firma vive en CardTrader.
        try:
            artcards.import_cardtrader_images(conn)
        except Exception:
            pass
        print(json.dumps({"catalog": stats, "artcards_moved": moved},
                         indent=2, ensure_ascii=False))
        return 0
    finally:
        conn.close()


def cmd_sync_prices(args) -> int:
    conn = _conn()
    try:
        if args.offline:
            stats = prices.refresh_from_cache(conn)
        else:
            settings = config.load_settings()
            client = ScryfallClient(
                delay=float(settings["request_delay"]),
                collection_delay=float(settings.get("collection_delay", 1.0)),
            )
            stats = prices.sync_prices(
                conn, client, progress=lambda msg, st: print(f"  {msg}", flush=True)
            )
        print(json.dumps(stats, indent=2, ensure_ascii=False))
        return 0
    finally:
        conn.close()


def cmd_resolve_collection(args) -> int:
    conn = _conn()
    try:
        client = ScryfallClient(delay=float(config.load_settings()["request_delay"]))
        result = catalog.resolve_collection_stubs(
            conn, client, progress=lambda msg, st: print(f"  {msg}", flush=True)
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    finally:
        conn.close()


def cmd_curate(args) -> int:
    conn = _conn()
    try:
        client = ScryfallClient(delay=float(config.load_settings()["request_delay"]))
        with db.transaction(conn):
            rules = curation.apply_curated_rules(
                conn, client, progress=lambda msg, st: print(f"  {msg}", flush=True)
            )
        with db.transaction(conn):
            candidates = curation.curate_candidates(
                conn, client=client, progress=lambda msg, st: print(f"  {msg}", flush=True)
            )
        path = curation.export_csv(conn)
        print(
            json.dumps(
                {"rules": rules, "candidates": candidates, "csv": path,
                 "summary": curation.summary(conn)},
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0
    finally:
        conn.close()


def cmd_scan_bulk(args) -> int:
    conn = _conn()
    try:
        meta = bulk.ensure_bulk(force=args.force, progress=lambda m: print(f"  {m}", flush=True))
        print(json.dumps({k: v for k, v in meta.items() if k != "download_uri"},
                         indent=2, ensure_ascii=False))
        stats = bulk.scan(conn, progress=lambda m: print(f"  {m}", flush=True))
        print(json.dumps({k: v for k, v in stats.items() if k != "findings"},
                         indent=2, ensure_ascii=False))
        if args.apply:
            client = ScryfallClient(delay=float(config.load_settings()["request_delay"]))
            with db.transaction(conn):
                applied = bulk.apply_findings(conn, client=client)
            print(json.dumps({"applied": applied}, indent=2, ensure_ascii=False))
        return 0
    finally:
        conn.close()


def cmd_curation_export(args) -> int:
    conn = _conn()
    try:
        path = curation.export_csv(conn, args.out, status=args.status)
        print(f"Exportado: {path}")
        print(json.dumps(curation.summary(conn), indent=2, ensure_ascii=False))
        return 0
    finally:
        conn.close()


def cmd_audit_bulk(args) -> int:
    conn = _conn()
    try:
        meta = bulk.ensure_bulk(force=args.force, progress=lambda m: print(f"  {m}", flush=True))
        print(json.dumps({k: v for k, v in meta.items() if k != "download_uri"},
                         indent=2, ensure_ascii=False))
        result = bulk.audit_catalog(
            conn,
            progress=lambda m: print(f"  {m}", flush=True),
            apply=not args.dry_run,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    finally:
        conn.close()


def cmd_review_sets(args) -> int:
    conn = _conn()
    try:
        client = ScryfallClient(delay=float(config.load_settings()["request_delay"]))
        sets = tuple(s.strip() for s in args.sets.split(",")) if args.sets else catalog.SMALL_FF_SETS
        result = catalog.review_sets_via_api(
            conn, client, set_codes=sets, progress=lambda m, st: print(f"  {m}", flush=True)
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    finally:
        conn.close()


def cmd_populate_artcards(args) -> int:
    conn = _conn()
    try:
        result = artcards.populate_review_from_catalog(conn)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    finally:
        conn.close()


def cmd_download_images(args) -> int:
    """Deja la cache de imagenes completa (cartas, artes e iconos de set)."""
    from . import images

    conn = _conn()
    try:
        total = conn.execute("SELECT COUNT(*) AS n FROM printings").fetchone()["n"]
        if not total:
            print("El catalogo esta vacio: ejecuta antes 'sync-catalog'.", file=sys.stderr)
            return 2
        print(f"Catalogo: {total} impresiones. Buscando imagenes de artes...", flush=True)
        try:
            arts = artcards.import_cardtrader_images(conn)
            print(f"  artes AFIN normales resueltas: {arts}", flush=True)
        except Exception as exc:
            print(f"  aviso: no se pudieron resolver las artes ({exc})", flush=True)

        sizes = tuple(s.strip() for s in args.sizes.split(",") if s.strip())
        db_path = db.database_path(conn)
        print(f"Descargando imagenes ({', '.join(sizes)})...", flush=True)
        images.download_all(db_path, sizes=sizes)
        last = -1
        while images.download_all_status()["running"]:
            status = images.download_all_status()
            if status["total"] and status["done"] != last:
                last = status["done"]
                pct = 100 * status["done"] / status["total"]
                print(f"  {status['done']}/{status['total']} ({pct:.0f}%)", flush=True)
            images.wait_for_download_all(timeout=5.0)
        status = images.download_all_status()
        if status.get("error"):
            print(f"Error: {status['error']}", file=sys.stderr)
            return 1
        print(json.dumps({"done": status["done"], "failed": status["failed"],
                          "cache": images.cache_stats()}, indent=2, ensure_ascii=False))
        return 0
    finally:
        conn.close()


def cmd_demo_data(args) -> int:
    """Carga una coleccion de ejemplo para ver la app sin datos reales."""
    from . import demo

    conn = _conn()
    try:
        if not args.keep:
            try:
                backup.backup_database(reason="antes-de-datos-de-prueba", keep=args.keep_backups)
            except Exception:
                pass
        with db.transaction(conn):
            stats = demo.load_demo_data(
                conn, days=args.days, max_cards=args.cards, replace=not args.keep
            )
        print(json.dumps(stats, indent=2, ensure_ascii=False))
        return 0
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        conn.close()


def cmd_serve(args) -> int:
    serve(port=args.port, open_browser=args.open)
    return 0


def cmd_export_artcards(args) -> int:
    conn = _conn()
    try:
        text = artcards.export_csv(conn, status=args.status)
        out = Path(args.out) if args.out else config.data_dir() / "artcards_revision.csv"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8-sig")
        print(f"Exportado: {out}")
        return 0
    finally:
        conn.close()


def cmd_stats(args) -> int:
    conn = _conn()
    try:
        print(json.dumps(collection.summary(conn), indent=2, ensure_ascii=False))
        return 0
    finally:
        conn.close()


def cmd_coverage(args) -> int:
    conn = _conn()
    try:
        cov = coverage.build_coverage(conn)
        path = coverage.write_report(conn, args.out) if not args.no_write else None
        if args.json:
            print(json.dumps(cov, indent=2, ensure_ascii=False))
        else:
            print(coverage.render_markdown(cov))
        if path:
            print(f"\nInforme escrito en: {path}")
        return 0
    finally:
        conn.close()


def cmd_backups(args) -> int:
    if args.create:
        path = backup.backup_database(reason=args.reason or "manual", keep=args.keep)
        print(f"Copia creada: {path}" if path else "No hay base de datos que copiar")
    rows = backup.list_backups(limit=args.limit)
    if not rows:
        print("Sin copias de seguridad.")
        return 0
    for row in rows:
        print(f"{row['modified_at']}  {row['bytes']:>10}  {row['name']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ff-mtg", description="Gestor local de MTG Final Fantasy")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="crea la BD y siembra la inclusion de sets")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("import", help="importa el CSV de ManaBox")
    p.add_argument("csv", nargs="?", help="ruta del CSV (por defecto el original)")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("sync-catalog", help="sincroniza catalogo desde Scryfall")
    p.add_argument("--sets", help="lista separada por comas (por defecto los incluidos)")
    p.add_argument("--limit", type=int, help="maximo de cartas por set (pruebas)")
    p.add_argument("--no-groups", action="store_true", help="no usar grupos g:fin or g:fic")
    p.add_argument("--no-watched", action="store_true", help="no buscar en sets genericos")
    p.set_defaults(func=cmd_sync_catalog)

    p = sub.add_parser("sync-prices", help="refresca precios Cardmarket EUR por lotes (/cards/collection)")
    p.add_argument("--offline", action="store_true", help="recalcula desde la cache local")
    p.set_defaults(func=cmd_sync_prices)

    p = sub.add_parser("serve", help="arranca la interfaz web local")
    p.add_argument("--port", type=int)
    p.add_argument("--open", action="store_true", help="abre el navegador")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("resolve-collection", help="resuelve contra Scryfall los IDs del CSV pendientes")
    p.set_defaults(func=cmd_resolve_collection)

    p = sub.add_parser("curate", help="aplica reglas curadas y cura las candidatas")
    p.set_defaults(func=cmd_curate)

    p = sub.add_parser("scan-bulk", help="descarga una vez all_cards y busca FF fuera de los sets vigilados")
    p.add_argument("--force", action="store_true", help="fuerza la descarga aunque no haya cambiado")
    p.add_argument("--apply", action="store_true", help="aplica los hallazgos al catalogo")
    p.set_defaults(func=cmd_scan_bulk)

    p = sub.add_parser("audit-bulk", help="audita TODO el catalogo contra all_cards")
    p.add_argument("--force", action="store_true", help="fuerza la descarga del bulk")
    p.add_argument("--dry-run", action="store_true", help="solo informa, no inserta")
    p.set_defaults(func=cmd_audit_bulk)

    p = sub.add_parser("review-sets", help="valida sets pequenos con /cards/search")
    p.add_argument("--sets", help="lista separada por comas (por defecto pf25,ppro,pspl,pw25)")
    p.set_defaults(func=cmd_review_sets)

    p = sub.add_parser("curation-export", help="exporta docs/curation.csv")
    p.add_argument("--out")
    p.add_argument("--status", choices=["included", "dismissed", "pending"])
    p.set_defaults(func=cmd_curation_export)

    p = sub.add_parser("export-artcards", help="exporta la lista de revision de art cards")
    p.add_argument("--status", choices=["pending", "confirmed", "discarded", "all"])
    p.add_argument("--out")
    p.set_defaults(func=cmd_export_artcards)

    p = sub.add_parser("populate-artcards", help="carga en revision todas las art cards del catalogo")
    p.set_defaults(func=cmd_populate_artcards)

    p = sub.add_parser("stats", help="resumen de la coleccion en JSON")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("coverage", help="informe de cobertura del catalogo")
    p.add_argument("--json", action="store_true", help="salida JSON en vez de markdown")
    p.add_argument("--out", help="ruta del informe (por defecto docs/coverage.md)")
    p.add_argument("--no-write", action="store_true", help="no escribir el fichero")
    p.set_defaults(func=cmd_coverage)

    p = sub.add_parser("backups", help="lista o crea copias de seguridad")
    p.add_argument("--create", action="store_true", help="crear una copia ahora")
    p.add_argument("--reason", help="motivo de la copia")
    p.add_argument("--keep", type=int, default=10, help="cuantas conservar")
    p.add_argument("--limit", type=int, default=20, help="cuantas listar")
    p.set_defaults(func=cmd_backups)

    p = sub.add_parser("download-images", help="descarga todas las imagenes a la cache local")
    p.add_argument("--sizes", default="small,normal,large",
                   help="tamanos separados por comas (small,normal,large,png)")
    p.set_defaults(func=cmd_download_images)

    p = sub.add_parser("demo-data", help="carga una coleccion de ejemplo (datos de prueba)")
    p.add_argument("--keep", action="store_true", help="anade encima de la coleccion actual")
    p.add_argument("--days", type=int, default=120, help="dias de historico a generar")
    p.add_argument("--cards", type=int, default=260, help="maximo de cartas de ejemplo")
    p.add_argument("--keep-backups", type=int, default=5, help="copias de seguridad a conservar")
    p.set_defaults(func=cmd_demo_data)

    return parser


def main(argv: list[str] | None = None) -> int:
    # Windows: la consola por defecto es cp1252 y el informe lleva tildes.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
