# SPDX-License-Identifier: MIT
"""Rutas y configuracion del proyecto.

Regla de oro: TODO vive dentro de la carpeta del proyecto (datos, cache y
ajustes). Nada de AppData, nada de registro de Windows, nada de permisos de
administrador. Asi la carpeta se puede copiar a un pendrive y sigue funcionando.

Variables de entorno opcionales (para pruebas o desplazamientos):
    FFMTG_DATA_DIR   -> carpeta de datos alternativa
    FFMTG_DB         -> ruta concreta del fichero SQLite
    FFMTG_PORT       -> puerto del servidor local
    FFMTG_HOST       -> interfaz de escucha (por defecto 127.0.0.1)
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = BASE_DIR / "web"
CONFIG_DIR = BASE_DIR / "config"
FIXTURES_DIR = BASE_DIR / "fixtures"
SETTINGS_FILE = CONFIG_DIR / "settings.json"
CATALOG_SETS_FILE = CONFIG_DIR / "catalog_sets.json"

#: Ajustes por defecto. Se pueden sobreescribir en config/settings.json.
DEFAULTS: dict = {
    "host": "127.0.0.1",
    "port": 8765,
    "open_browser": True,
    "scryfall_user_agent": (
        "ff-mtg/0.1 (app local de coleccion personal; contacto: usuario local)"
    ),
    # Scryfall pide no pasar de ~10 peticiones/segundo. 0.12 s es prudente.
    "request_delay": 0.12,
    "collection_delay": 1.0,
    "http_timeout": 30,
    "allow_image_download": True,
    "image_size": "normal",
    "price_currency": "EUR",
    "missing_target_quantity": 1,
    "missing_default_language": "en",
    # Copias de seguridad automaticas antes de escribir (ver app/backup.py)
    "backup_enabled": True,
    "backup_keep": 10,
    # Precios: actualizacion automatica al arrancar solo si toca (no en cada arranque)
    "prices_auto_update": True,
    "prices_auto_update_hours": 24,
    # Copia extra de cada backup en otra carpeta (p.ej. OneDrive). Vacio = no.
    "backup_extra_dir": "",
    # Aviso de sets nuevos de Final Fantasy (consulta /sets al arrancar si toca)
    "new_sets_check": True,
    "new_sets_check_hours": 24,
    # Acceso desde la red local (Wi-Fi): por defecto SOLO 127.0.0.1.
    # Al activarlo, el servidor escucha en 0.0.0.0 (requiere reiniciar).
    "allow_lan": False,
}


def settings_file() -> Path:
    """Fichero de ajustes (FFMTG_SETTINGS_FILE permite usar otro en pruebas)."""
    env = os.environ.get("FFMTG_SETTINGS_FILE")
    return Path(env).expanduser() if env else SETTINGS_FILE


def data_dir() -> Path:
    """Carpeta de datos (BD, cache, logs)."""
    env = os.environ.get("FFMTG_DATA_DIR")
    return Path(env).expanduser().resolve() if env else BASE_DIR / "data"


def db_path() -> Path:
    env = os.environ.get("FFMTG_DB")
    return Path(env).expanduser().resolve() if env else data_dir() / "ffmtg.db"


def cache_dir() -> Path:
    return data_dir() / "cache"


def image_cache_dir() -> Path:
    return cache_dir() / "images"


def icon_cache_dir() -> Path:
    return cache_dir() / "icons"


def log_dir() -> Path:
    return data_dir() / "logs"


def backup_dir() -> Path:
    return data_dir() / "backups"


def ensure_dirs() -> None:
    for path in (data_dir(), cache_dir(), image_cache_dir(), icon_cache_dir(),
                 log_dir(), backup_dir(), CONFIG_DIR):
        path.mkdir(parents=True, exist_ok=True)


def instance_id() -> str:
    """Identificador estable de esta instalacion (para el lanzador del .exe).

    Vive en `data/.instance`. Sirve para que el lanzador sepa si el servidor
    que ya escucha en el puerto es SU servidor o el de otra copia de la app.
    """
    path = data_dir() / ".instance"
    try:
        if path.exists():
            value = path.read_text(encoding="utf-8").strip()
            if value:
                return value
    except OSError:
        pass
    value = uuid.uuid4().hex
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding="utf-8")
    except OSError:
        pass
    return value


def load_settings() -> dict:
    """DEFAULTS + config/settings.json + variables de entorno."""
    settings = dict(DEFAULTS)
    path = settings_file()
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                settings.update({k: v for k, v in raw.items() if not k.startswith("_")})
        except (OSError, json.JSONDecodeError):
            # Un settings.json roto no debe impedir arrancar la app.
            pass

    if os.environ.get("FFMTG_PORT"):
        settings["port"] = int(os.environ["FFMTG_PORT"])
    if os.environ.get("FFMTG_HOST"):
        settings["host"] = os.environ["FFMTG_HOST"]
    return settings


def save_settings(patch: dict) -> dict:
    """Guarda solo las claves indicadas, conservando el resto del fichero."""
    path = settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    current = {}
    if path.exists():
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            current = {}
    current.update(patch)
    path.write_text(
        json.dumps(current, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return load_settings()
