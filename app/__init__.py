# SPDX-License-Identifier: MIT
"""ff-mtg: gestor local de coleccion Magic: The Gathering - Final Fantasy.

App portable, sin dependencias externas (solo biblioteca estandar de Python).
"""

from pathlib import Path


def _read_version() -> str:
    """Lee la version unica del fichero VERSION en la raiz del proyecto."""
    try:
        return (Path(__file__).resolve().parent.parent / "VERSION").read_text(
            encoding="utf-8"
        ).strip()
    except OSError:
        return "0.0.0"


__version__ = _read_version()
__all__ = ["__version__"]
