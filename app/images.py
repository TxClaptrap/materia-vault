# SPDX-License-Identifier: MIT
"""Cache local de imagenes de Scryfall.

Politica de esta fase: NADA de descargas masivas. La imagen se pide cuando la
UI la necesita (una a una) y se guarda en data/cache/images. Si no hay red o la
descarga esta desactivada, se devuelve None y la UI pinta un marcador.

Soporta las dos caras de las cartas de doble cara: la trasera se saca del
`raw_json` ya guardado (no hace falta migracion ni peticion extra).

Prefetch opcional: `prefetch()` calienta en segundo plano (ThreadPoolExecutor)
solo las imagenes de la pagina que el usuario esta viendo, con un tope de IDs y
sin bloquear la respuesta HTTP. Nunca recorre el catalogo.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import config

SIZES = {"small": "image_small", "normal": "image_normal", "large": "image_large", "png": "image_png"}
FACE_SIZES = {"small": "small", "normal": "normal", "large": "large", "png": "png"}

#: Maximo de IDs que acepta una peticion de prefetch (solo la pagina visible).
PREFETCH_LIMIT = 120
#: Hilos de descarga en segundo plano.
PREFETCH_WORKERS = 5
#: TTL (s) de las estadisticas de cache: evita recorrer el directorio en cada /api/summary.
_STATS_TTL = 10.0

_stats_cache: dict = {"at": 0.0, "value": None}
_stats_lock = threading.Lock()
_prefetch_lock = threading.Lock()
_prefetch_pending: set[str] = set()
_prefetch_futures: list = []
_executor: ThreadPoolExecutor | None = None


def cache_path(scryfall_id: str, size: str = "normal", face: str = "front") -> Path:
    safe = "".join(ch for ch in scryfall_id if ch.isalnum() or ch in "-_")
    ext = "png" if size == "png" else "jpg"
    suffix = "_back" if face == "back" else ""
    return config.image_cache_dir() / f"{safe}_{size}{suffix}.{ext}"


def _back_uri(conn, scryfall_id: str, size: str) -> str | None:
    row = conn.execute(
        "SELECT raw_json FROM printings WHERE scryfall_id = ?", (scryfall_id,)
    ).fetchone()
    if not row or not row["raw_json"]:
        return None
    try:
        card = json.loads(row["raw_json"])
    except (TypeError, json.JSONDecodeError):
        return None
    faces = card.get("card_faces") or []
    if len(faces) < 2:
        return None
    uris = faces[1].get("image_uris") or {}
    return uris.get(FACE_SIZES.get(size, "normal"))


def image_url(conn, scryfall_id: str, size: str = "normal", face: str = "front") -> str | None:
    if face == "back":
        return _back_uri(conn, scryfall_id, size)
    column = SIZES.get(size, "image_normal")
    row = conn.execute(
        f"SELECT {column} AS url FROM printings WHERE scryfall_id = ?", (scryfall_id,)
    ).fetchone()
    return row["url"] if row and row["url"] else None


def _download_bytes(url: str, user_agent: str) -> bytes | None:
    """Descarga una imagen (aislado para poder simularlo en tests)."""
    req = urllib.request.Request(url, headers={"User-Agent": user_agent})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read()
    except Exception:
        return None


def _invalidate_stats() -> None:
    with _stats_lock:
        _stats_cache["at"] = 0.0
        _stats_cache["value"] = None


def get_image(
    conn,
    scryfall_id: str,
    size: str = "normal",
    allow_download: bool | None = None,
    user_agent: str | None = None,
    face: str = "front",
) -> Path | None:
    """Devuelve la ruta cacheada, descargandola si hace falta y se permite."""
    config.ensure_dirs()
    path = cache_path(scryfall_id, size, face)
    if path.exists() and path.stat().st_size > 0:
        return path

    if allow_download is None:
        allow_download = bool(config.load_settings().get("allow_image_download", True))
    if not allow_download:
        return None

    url = image_url(conn, scryfall_id, size, face)
    if not url:
        return None

    ua = user_agent or config.load_settings()["scryfall_user_agent"]
    data = _download_bytes(url, ua)
    if not data:
        return None
    # Fichero temporal unico por hilo: dos descargas simultaneas de la misma
    # imagen (prefetch + navegador) no se pisan.
    tmp = path.with_suffix(f"{path.suffix}.{os.getpid()}.{threading.get_ident()}.part")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    except OSError:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    _invalidate_stats()
    return path if path.exists() else None


def cache_stats() -> dict:
    """Tamano de la cache (con TTL corto y recuento via scandir)."""
    directory = config.image_cache_dir()
    dir_key = str(directory)
    now = time.monotonic()
    with _stats_lock:
        cached = _stats_cache["value"]
        if (
            cached is not None
            and _stats_cache.get("dir") == dir_key
            and now - _stats_cache["at"] < _STATS_TTL
        ):
            return dict(cached)
    files = 0
    total = 0
    if directory.exists():
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    try:
                        if entry.is_file():
                            files += 1
                            total += entry.stat().st_size
                    except OSError:
                        continue
        except OSError:
            pass
    value = {"files": files, "bytes": total}
    with _stats_lock:
        _stats_cache["at"] = now
        _stats_cache["dir"] = dir_key
        _stats_cache["value"] = value
    return dict(value)


# --------------------------------------------------------------------------
# Prefetch bajo demanda (solo la pagina visible)
# --------------------------------------------------------------------------
def _get_executor() -> ThreadPoolExecutor:
    global _executor
    with _prefetch_lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(
                max_workers=PREFETCH_WORKERS, thread_name_prefix="ffmtg-img"
            )
        return _executor


def _prefetch_one(db_path, scryfall_id: str, size: str, user_agent: str | None) -> None:
    from . import db as db_module

    key = f"{db_path}|{scryfall_id}|{size}"
    conn = None
    try:
        conn = db_module.connect(db_path)
        get_image(conn, scryfall_id, size=size, allow_download=True, user_agent=user_agent)
    except Exception:
        pass
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        with _prefetch_lock:
            _prefetch_pending.discard(key)


def prefetch(
    db_path,
    scryfall_ids: list[str],
    size: str = "normal",
    allow_download: bool | None = None,
    user_agent: str | None = None,
    limit: int = PREFETCH_LIMIT,
) -> dict:
    """Encola descargas de las imagenes que falten y devuelve el acto seguido.

    No bloquea: el trabajo lo hacen los hilos del pool. Solo acepta IDs unicos,
    como maximo `limit`, y nunca descarga si `allow_download` es falso.
    """
    if allow_download is None:
        allow_download = bool(config.load_settings().get("allow_image_download", True))
    wanted = [sid for sid in dict.fromkeys(scryfall_ids or []) if sid]
    if not allow_download:
        return {"requested": len(wanted), "queued": 0, "cached": 0, "disabled": True}
    wanted = wanted[: max(0, int(limit))]
    if not wanted:
        return {"requested": 0, "queued": 0, "cached": 0, "disabled": False}

    config.ensure_dirs()
    queued = 0
    cached = 0
    to_run: list[tuple[str, str]] = []
    with _prefetch_lock:
        for sid in wanted:
            path = cache_path(sid, size)
            try:
                if path.exists() and path.stat().st_size > 0:
                    cached += 1
                    continue
            except OSError:
                pass
            key = f"{db_path}|{sid}|{size}"
            if key in _prefetch_pending:
                continue
            _prefetch_pending.add(key)
            to_run.append((key, sid))
    if to_run:
        executor = _get_executor()
        for key, sid in to_run:
            queued += 1
            future = executor.submit(_prefetch_one, db_path, sid, size, user_agent)
            with _prefetch_lock:
                _prefetch_futures.append(future)
                if len(_prefetch_futures) > 256:
                    del _prefetch_futures[:-128]
    return {"requested": len(wanted), "queued": queued, "cached": cached, "disabled": False}


def prefetch_pending() -> int:
    with _prefetch_lock:
        return len(_prefetch_pending)


# --------------------------------------------------------------------------
# Descarga completa (para dejar la app 100% offline)
# --------------------------------------------------------------------------
#: Estado del trabajo de descarga completa (uno a la vez).
_download_all_state: dict = {
    "running": False,
    "total": 0,
    "done": 0,
    "failed": 0,
    "started_at": None,
    "finished_at": None,
    "error": None,
}
_download_all_lock = threading.Lock()
_download_all_thread: threading.Thread | None = None


def download_all_status() -> dict:
    with _download_all_lock:
        return dict(_download_all_state)


def _all_items(fn, conn, **kwargs) -> list[dict]:
    """Recorre todas las paginas de un listado (per_page tiene tope interno)."""
    items: list[dict] = []
    page = 1
    while page <= 200:
        data = fn(conn, page=page, per_page=300, **kwargs)
        batch = data.get("items") or []
        items.extend(batch)
        if not batch or len(items) >= int(data.get("total") or 0):
            break
        page += 1
    return items


def _collect_targets(conn) -> tuple[list[str], list[int]]:
    """(ids de Scryfall de cartas, ids de artes) que la app puede mostrar."""
    from . import groups as groups_mod

    card_ids: set[str] = set()
    for fn in (groups_mod.collection_groups, groups_mod.missing_groups):
        try:
            for item in _all_items(fn, conn):
                sid = item.get("scryfall_id")
                if sid:
                    card_ids.add(str(sid))
        except Exception:
            continue

    # Cartas apuntadas en listas (pueden no estar ni en coleccion ni en faltantes).
    try:
        for row in conn.execute(
            """SELECT DISTINCT v.scryfall_id AS sid
                 FROM custom_list_items li
                 JOIN variants v ON v.id = li.variant_id
                WHERE v.scryfall_id IS NOT NULL"""
        ):
            if row["sid"]:
                card_ids.add(str(row["sid"]))
    except Exception:
        pass

    art_ids: set[int] = set()
    for owned in (True, False):
        try:
            data = groups_mod._art_page(
                conn, owned=owned, kind="art", page=1, per_page=300
            )
            for item in data.get("items") or []:
                art_ids.add(int(item["artcard_id"]))
        except Exception:
            continue
    return sorted(card_ids), sorted(art_ids)


def ensure_set_icons(conn, user_agent: str | None = None) -> int:
    """Descarga y cachea el SVG del icono de todos los sets del catalogo."""
    config.ensure_dirs()
    ua = user_agent or config.load_settings()["scryfall_user_agent"]
    rows = conn.execute(
        """SELECT DISTINCT p.set_code AS code, s.icon_svg_uri AS uri
             FROM printings p JOIN sets s ON s.code = p.set_code
            WHERE p.is_stub = 0 AND s.icon_svg_uri IS NOT NULL"""
    ).fetchall()
    saved = 0
    for row in rows:
        code = (row["code"] or "").lower()
        if not code:
            continue
        path = config.icon_cache_dir() / f"{code}.svg"
        try:
            if path.exists() and path.stat().st_size > 0:
                continue
        except OSError:
            pass
        data = _download_bytes(row["uri"], ua)
        if not data or b"<svg" not in data[:400].lower():
            continue
        try:
            tmp = path.with_suffix(".svg.part")
            tmp.write_bytes(data)
            tmp.replace(path)
            saved += 1
        except OSError:
            continue
    return saved


def _download_one(db_path, sid, size, art_id, user_agent) -> bool:
    from . import artcards
    from . import db as db_module

    conn = None
    try:
        conn = db_module.connect(db_path)
        if art_id is not None:
            return artcards.get_artcard_image(
                conn, art_id, size=size, allow_download=True, user_agent=user_agent
            ) is not None
        return get_image(
            conn, sid, size=size, allow_download=True, user_agent=user_agent
        ) is not None
    except Exception:
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _download_all_worker(db_path, sizes, user_agent) -> None:
    from . import db as db_module

    conn = None
    try:
        conn = db_module.connect(db_path)
        card_ids, art_ids = _collect_targets(conn)
        # Los iconos de set tambien van en la cache (son SVG minusculos).
        try:
            ensure_set_icons(conn, user_agent)
        except Exception:
            pass
    except Exception as exc:  # pragma: no cover - salvaguarda
        with _download_all_lock:
            _download_all_state["error"] = str(exc)
            _download_all_state["running"] = False
            _download_all_state["finished_at"] = time.time()
        return
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    tasks: list[tuple[str | None, str, int | None]] = []
    for sid in card_ids:
        for size in sizes:
            tasks.append((sid, size, None))
    for art_id in art_ids:
        for size in sizes:
            tasks.append((None, size, art_id))
    with _download_all_lock:
        _download_all_state.update({"total": len(tasks), "done": 0, "failed": 0})

    try:
        with ThreadPoolExecutor(max_workers=PREFETCH_WORKERS,
                                thread_name_prefix="ffmtg-dl") as pool:
            futures = [
                pool.submit(_download_one, db_path, sid, size, art_id, user_agent)
                for sid, size, art_id in tasks
            ]
            for future in futures:
                try:
                    ok = bool(future.result())
                except Exception:
                    ok = False
                with _download_all_lock:
                    _download_all_state["done"] += 1
                    if not ok:
                        _download_all_state["failed"] += 1
    except Exception as exc:  # pragma: no cover - salvaguarda
        with _download_all_lock:
            _download_all_state["error"] = str(exc)
    finally:
        with _download_all_lock:
            _download_all_state["running"] = False
            _download_all_state["finished_at"] = time.time()


def download_all(
    db_path,
    sizes: tuple[str, ...] = ("small", "normal", "large"),
    user_agent: str | None = None,
) -> dict:
    """Lanza en segundo plano la descarga de TODAS las imagenes de la app."""
    global _download_all_thread
    with _download_all_lock:
        if _download_all_state["running"]:
            return {"started": False, "running": True, **_download_all_state}
        _download_all_state.update({
            "running": True, "total": 0, "done": 0, "failed": 0,
            "started_at": time.time(), "finished_at": None, "error": None,
        })
    thread = threading.Thread(
        target=_download_all_worker,
        args=(db_path, tuple(sizes), user_agent),
        name="ffmtg-download-all",
        daemon=True,
    )
    _download_all_thread = thread
    thread.start()
    return {"started": True, "running": True}


def wait_for_download_all(timeout: float = 60.0) -> bool:
    """Espera a que termine la descarga completa (utilidad de tests)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not download_all_status()["running"]:
            return True
        time.sleep(0.05)
    return False


def wait_for_prefetch(timeout: float = 10.0) -> bool:
    """Espera a que terminen los trabajos de prefetch (utilidad de tests)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with _prefetch_lock:
            pending = len(_prefetch_pending)
        if pending == 0:
            return True
        time.sleep(0.02)
    return False
