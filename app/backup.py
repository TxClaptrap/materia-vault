# SPDX-License-Identifier: MIT
"""Copias de seguridad de la base de datos.

Se usa la **backup API de SQLite** (``sqlite3.Connection.backup``), que hace una
copia consistente incluso con la base de datos en uso y con WAL activo. Nunca se
copia el fichero a pelo: eso puede capturar un estado a medias.

Politica:
  * destino: ``data/backups/ffmtg-AAAAMMDD-HHMMSS-<motivo>.db``
  * retencion: se conservan las N mas recientes (``backup_keep``, 10 por defecto)
  * se lanza automaticamente antes de importar el CSV, sincronizar el catalogo
    y actualizar precios.
"""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from . import config

#: Resultado de la ultima copia extra (carpeta configurable `backup_extra_dir`).
LAST_EXTRA: dict = {"dir": None, "path": None, "error": None}


def extra_dir(settings: dict | None = None) -> str:
    """Carpeta extra configurada (vacia = desactivada)."""
    settings = settings if settings is not None else config.load_settings()
    return str(settings.get("backup_extra_dir") or "").strip()


def copy_to_extra_dir(dest: Path, settings: dict | None = None) -> dict:
    """Copia el .db recien creado a `backup_extra_dir` con el mismo nombre.

    Si falla (permisos, unidad desconectada...) NO rompe el backup local: se
    guarda el error en `LAST_EXTRA` y se devuelve.
    """
    directory = extra_dir(settings)
    info = {"dir": directory or None, "path": None, "error": None}
    if not directory:
        LAST_EXTRA.update(info)
        return info
    try:
        target_dir = Path(directory).expanduser()
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / dest.name
        shutil.copy2(dest, target)
        info["path"] = str(target)
    except Exception as exc:  # nunca romper el backup local por la copia extra
        info["error"] = f"no se pudo copiar la copia extra a {directory}: {exc}"
    LAST_EXTRA.update(info)
    return info


def last_extra() -> dict:
    return dict(LAST_EXTRA)


def test_extra_dir(path: str | None = None) -> dict:
    """Comprueba que la carpeta extra existe o se puede crear y escribir."""
    directory = (path if path is not None else extra_dir()).strip()
    if not directory:
        return {"ok": False, "dir": None, "error": "Indica una carpeta"}
    try:
        target_dir = Path(directory).expanduser()
        target_dir.mkdir(parents=True, exist_ok=True)
        probe = target_dir / f".ffmtg-prueba-{os.getpid()}.tmp"
        probe.write_bytes(b"ok")
        probe.unlink()
        return {"ok": True, "dir": str(target_dir), "error": None}
    except Exception as exc:
        return {"ok": False, "dir": directory, "error": str(exc)}


def _safe_reason(reason: str) -> str:
    text = re.sub(r"[^a-z0-9_-]+", "-", (reason or "manual").lower()).strip("-")
    return (text or "manual")[:24]


def backup_database(
    reason: str = "manual",
    keep: int | None = None,
    db_path: str | Path | None = None,
) -> Path | None:
    """Crea una copia consistente. Devuelve la ruta o None si no hay BD."""
    src_path = Path(db_path) if db_path else config.db_path()
    if not src_path.exists() or src_path.stat().st_size == 0:
        return None

    settings = config.load_settings()
    if keep is None:
        keep = int(settings.get("backup_keep", 10))

    dest_dir = config.backup_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = f"ffmtg-{stamp}-{_safe_reason(reason)}"
    dest = dest_dir / f"{base}.db"
    suffix = 1
    while dest.exists():
        dest = dest_dir / f"{base}-{suffix}.db"
        suffix += 1

    source = sqlite3.connect(str(src_path), timeout=30)
    try:
        target = sqlite3.connect(str(dest))
        try:
            with target:
                source.backup(target)
        finally:
            target.close()
    finally:
        source.close()

    prune_backups(keep)
    copy_to_extra_dir(dest, settings)
    return dest


def prune_backups(keep: int = 10) -> list[Path]:
    """Borra las copias mas antiguas dejando las `keep` mas recientes."""
    directory = config.backup_dir()
    if not directory.exists():
        return []
    files = sorted(
        (p for p in directory.glob("ffmtg-*.db") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    removed: list[Path] = []
    for old in files[max(0, int(keep)):]:
        try:
            old.unlink()
            removed.append(old)
        except OSError:
            continue
    return removed


def list_backups(limit: int = 20) -> list[dict]:
    directory = config.backup_dir()
    if not directory.exists():
        return []
    files = sorted(
        (p for p in directory.glob("ffmtg-*.db") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    out = []
    for path in files[:limit]:
        stat = path.stat()
        out.append(
            {
                "name": path.name,
                "bytes": stat.st_size,
                "modified_at": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
            }
        )
    return out


def backup_before_write(reason: str, conn=None) -> Path | None:
    """Atajo que respeta el interruptor `backup_enabled`.

    Si se pasa la conexion, se copia ESA base de datos (la que se va a
    modificar), no la ruta por defecto.
    """
    if not config.load_settings().get("backup_enabled", True):
        return None
    db_path = None
    if conn is not None:
        from . import db as db_module

        db_path = db_module.database_path(conn)
    return backup_database(reason=reason, db_path=db_path)
