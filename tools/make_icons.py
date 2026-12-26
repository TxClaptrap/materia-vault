# SPDX-License-Identifier: MIT
"""Genera el icono de Materia Vault (una materia) con la biblioteca estandar.

Uso:
    python tools/make_icons.py

Escribe:
    web/icons/icon-192.png            192x192  (proposito "any")
    web/icons/icon-512.png            512x512  (proposito "any")
    web/icons/icon-512-maskable.png   512x512  (proposito "maskable", fondo oscuro)
    web/icons/apple-touch-icon.png    180x180  (iOS)
    tools/launcher/app.ico            16, 24, 32, 48, 64, 128 y 256 px

Diseno: una esfera tipo materia (degradado radial violeta, brillo especular,
borde interior y un destello). Todo se dibuja por supersampling, sin Pillow.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "web" / "icons"
ICO_PATH = ROOT / "tools" / "launcher" / "app.ico"

BG = (8, 8, 10)                    # #08080a (solo en el maskable)
CORE = (208, 190, 255)             # centro de la esfera
EDGE = (52, 26, 140)               # borde de la esfera
RIM = (34, 18, 96)                 # aro interior
WHITE = (255, 255, 255)


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return low if value < low else high if value > high else value


def _mix(a, b, t: float):
    t = _clamp(t)
    return (
        a[0] + (b[0] - a[0]) * t,
        a[1] + (b[1] - a[1]) * t,
        a[2] + (b[2] - a[2]) * t,
    )


def _sample(px: float, py: float, size: float, radius_factor: float, maskable: bool):
    """Color RGBA (0-255) de un punto, con antialias por supersampling."""
    cx = cy = size / 2.0
    r = size / 2.0 * radius_factor
    dx = px - cx
    dy = py - cy
    dist = (dx * dx + dy * dy) ** 0.5

    # Fondo: transparente, o el oscuro de la app en el icono maskable.
    base = BG if maskable else None
    if dist > r:
        return (*base, 255) if base else (0, 0, 0, 0)

    # --- esfera: degradado radial con el foco arriba a la izquierda ---
    fx = cx - r * 0.28
    fy = cy - r * 0.32
    fd = ((px - fx) ** 2 + (py - fy) ** 2) ** 0.5
    t = _clamp(fd / (r * 1.30)) ** 0.85
    color = _mix(CORE, EDGE, t)

    # --- brillo especular ---
    hx = cx - r * 0.60
    hy = cy - r * 0.78
    rx, ry = r * 0.39, r * 0.26
    q = (((px - hx) / rx) ** 2 + ((py - hy) / ry) ** 2) ** 0.5
    if q < 1.0:
        color = _mix(color, WHITE, (1.0 - q) ** 1.6 * 0.65)

    # --- destello (estrella de cuatro puntas) ---
    sx = cx - r * 0.44
    sy = cy - r * 0.54
    sr = r * 0.095
    ax = abs(px - sx) / sr
    ay = abs(py - sy) / sr
    if (ax + ay * 0.30) <= 1.0 or (ax * 0.30 + ay) <= 1.0:
        color = _mix(color, WHITE, 0.78)

    # --- aro interior ---
    width = max(1.0, size * 0.008)
    if abs(dist - (r - width / 2.0)) <= width / 2.0:
        color = _mix(color, RIM, 0.45)

    return (int(round(color[0])), int(round(color[1])), int(round(color[2])), 255)


def render(size: int, maskable: bool = False) -> list[bytearray]:
    radius_factor = 0.70 if maskable else 0.86
    samples = 4 if size <= 64 else 3 if size <= 256 else 2
    rows: list[bytearray] = []
    for y in range(size):
        row = bytearray()
        for x in range(size):
            tr = tg = tb = ta = 0.0
            for sy in range(samples):
                py = y + (sy + 0.5) / samples
                for sx in range(samples):
                    px = x + (sx + 0.5) / samples
                    r, g, b, a = _sample(px, py, size, radius_factor, maskable)
                    tr += r * a
                    tg += g * a
                    tb += b * a
                    ta += a
            n = samples * samples
            if ta <= 0:
                row += bytes((0, 0, 0, 0))
            else:
                row += bytes((
                    int(round(tr / ta)),
                    int(round(tg / ta)),
                    int(round(tb / ta)),
                    int(round(ta / n)),
                ))
        rows.append(row)
    return rows


def _chunk(tag: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + tag
        + data
        + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


def png_bytes(size: int, rows: list[bytearray]) -> bytes:
    raw = b"".join(b"\x00" + bytes(row) for row in rows)
    png = b"\x89PNG\r\n\x1a\n"
    # 8 bits por canal, RGBA (color type 6), sin entrelazado.
    png += _chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
    png += _chunk(b"IDAT", zlib.compress(raw, 9))
    png += _chunk(b"IEND", b"")
    return png


def write_png(path: Path, size: int, rows: list[bytearray]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png_bytes(size, rows))


def write_ico(path: Path, sizes: tuple[int, ...]) -> None:
    """ICO con cada tamano como PNG embebido (soportado desde Vista)."""
    images = [(size, png_bytes(size, render(size))) for size in sizes]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for size, data in images:
        entries += struct.pack(
            "<BBBBHHII",
            0 if size >= 256 else size,
            0 if size >= 256 else size,
            0, 0, 1, 32, len(data), offset,
        )
        offset += len(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + entries + b"".join(data for _size, data in images))


TARGETS = (
    ("icon-192.png", 192, False),
    ("icon-512.png", 512, False),
    ("icon-512-maskable.png", 512, True),
    ("apple-touch-icon.png", 180, False),
)
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)


def main() -> None:
    for name, size, maskable in TARGETS:
        target = OUT_DIR / name
        write_png(target, size, render(size, maskable=maskable))
        print(f"{name}: {size}x{size} -> {target} ({target.stat().st_size} bytes)")
    write_ico(ICO_PATH, ICO_SIZES)
    print(f"app.ico: {', '.join(map(str, ICO_SIZES))} px -> {ICO_PATH} "
          f"({ICO_PATH.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
