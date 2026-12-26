# SPDX-License-Identifier: MIT
"""Conexion y utilidades de SQLite."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import config

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def _migrate_price_at_add(conn: sqlite3.Connection) -> None:
    """Backfill: price_at_add = purchase_price donde falte (idempotente)."""
    conn.execute(
        """UPDATE collection_items SET price_at_add = purchase_price
           WHERE price_at_add IS NULL AND purchase_price IS NOT NULL"""
    )


def now_iso() -> str:
    """Marca de tiempo UTC en ISO-8601 (la UI la pasa a hora local)."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    db_file = Path(path) if path else config.db_path()
    db_file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_file), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # WAL solo se escribe si la base aun no esta en WAL (evita lock de escritura
    # en cada conexion, que se abre por peticion HTTP).
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        if str(mode).lower() != "wal" and str(db_file) != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL")
    except sqlite3.DatabaseError:
        pass
    conn.execute("PRAGMA synchronous = NORMAL")
    # Rendimiento (por conexion; son baratos y no cambian el comportamiento):
    conn.execute("PRAGMA temp_store = MEMORY")        # tablas temporales en RAM
    conn.execute("PRAGMA cache_size = -16000")        # ~16 MB de cache de paginas
    conn.execute("PRAGMA mmap_size = 268435456")      # mapea hasta 256 MB del fichero
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    conn.execute(
        "INSERT INTO meta(key, value) VALUES('schema_version', '2') "
        "ON CONFLICT(key) DO UPDATE SET value = '2'"
    )
    # Migraciones incrementales para bases de datos creadas en versiones previas.
    _ensure_column(conn, "printings", "inclusion_source", "TEXT")
    _ensure_column(conn, "artcard_review", "owned", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "collection_items", "price_at_add", "REAL")
    _ensure_column(conn, "artcard_catalog", "image_art_crop", "TEXT")
    _ensure_column(conn, "artcard_catalog", "image_art", "TEXT")
    _ensure_column(conn, "artcard_catalog", "image_crop_bottom", "INTEGER NOT NULL DEFAULT 0")
    _migrate_artcards_owned(conn)
    _migrate_ignored_groups(conn)
    _migrate_price_at_add(conn)
    _migrate_artcard_images(conn)


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    """Anade una columna si no existe (SQLite no tiene ADD COLUMN IF NOT EXISTS)."""
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def _migrate_artcards_owned(conn: sqlite3.Connection) -> None:
    """confirmed -> owned=1 (idempotente). El resto se queda en 0."""
    conn.execute(
        "UPDATE artcard_review SET owned = 1 WHERE status = 'confirmed' AND owned = 0"
    )
    # Limpia notas generadas por versiones anteriores (no aportan nada al usuario).
    conn.execute(
        """UPDATE artcard_review SET notes = NULL
           WHERE notes LIKE '%PENDIENTE DE CONFIRMACION%'
              OR notes LIKE '%El usuario indica%'
              OR notes LIKE '%Detectada en la importacion%'"""
    )


def _migrate_artcard_images(conn: sqlite3.Connection) -> None:
    """Rellena la imagen sin firma de las artes AFIN normales (idempotente).

    Scryfall solo tiene la version firmada de la art card AFIN; para la normal se
    usa el art_crop de la carta base en ingles (ver artcards.resolve_catalog_images).
    """
    from . import artcards

    artcards.resolve_catalog_images(conn)


def _migrate_ignored_groups(conn: sqlite3.Connection) -> None:
    """Pasa las ignoradas por variante a ignoradas por grupo + acabado."""
    conn.execute(
        """INSERT INTO ignored_groups (group_key, finish, reason, created_at)
           SELECT p.set_code || '|' || p.collector_number || '|' || COALESCE(p.oracle_id, ''),
                  v.finish, i.reason, i.created_at
           FROM ignored_missing i
           JOIN variants v ON v.id = i.variant_id
           JOIN printings p ON p.scryfall_id = v.scryfall_id
           ON CONFLICT(group_key, finish) DO NOTHING"""
    )


@contextmanager
def transaction(conn: sqlite3.Connection):
    conn.execute("BEGIN")
    try:
        yield conn
    except Exception:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def rows_to_dicts(rows) -> list[dict]:
    return [dict(row) for row in rows]


def database_path(conn: sqlite3.Connection) -> Path | None:
    """Ruta del fichero principal de la conexion (None si es en memoria)."""
    for row in conn.execute("PRAGMA database_list"):
        if row["name"] == "main" and row["file"]:
            return Path(row["file"])
    return None


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None):
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def log_start(conn: sqlite3.Connection, kind: str, message: str = "") -> int:
    cur = conn.execute(
        "INSERT INTO sync_log(kind, status, started_at, message) VALUES(?, 'running', ?, ?)",
        (kind, now_iso(), message),
    )
    return int(cur.lastrowid)


def log_finish(
    conn: sqlite3.Connection,
    log_id: int,
    status: str,
    message: str = "",
    detail: dict | None = None,
) -> None:
    import json

    conn.execute(
        "UPDATE sync_log SET status = ?, finished_at = ?, message = ?, detail = ? WHERE id = ?",
        (
            status,
            now_iso(),
            message,
            json.dumps(detail, ensure_ascii=False) if detail else None,
            log_id,
        ),
    )
