"""Рисует значок приложения: `src/newsagg/ui/assets/newsagg.ico` и `newsagg.png`.

Значок — терракотовый скруглённый квадрат с тремя кремовыми строками (заголовок и две
строки текста): лента новостей в цветах темы (`ui/theme.py`). Скрипт без зависимостей —
сам растеризует фигуры и пишет PNG и ICO, поэтому значок можно перерисовать, поправив числа:

    .venv\\Scripts\\python.exe scripts\\make_icon.py
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "src" / "newsagg" / "ui" / "assets"
SIZES = (16, 24, 32, 48, 64, 128, 256)
SAMPLES = 4  # сглаживание: 4×4 точки на пиксель

BG_TOP = (198, 106, 66)
BG_BOTTOM = (164, 76, 48)
CREAM = (255, 246, 234)

# Фигуры в долях стороны: (x0, y0, x1, y1, радиус, непрозрачность)
BACKGROUND = (0.03, 0.03, 0.97, 0.97, 0.22)
BARS = (
    (0.23, 0.26, 0.77, 0.39, 0.065, 1.0),  # заголовок
    (0.23, 0.50, 0.77, 0.575, 0.0375, 0.82),
    (0.23, 0.675, 0.58, 0.75, 0.0375, 0.82),
)


def inside(x: float, y: float, x0: float, y0: float, x1: float, y1: float, r: float) -> bool:
    """Лежит ли точка в прямоугольнике со скруглёнными углами."""
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        return False
    cx = min(max(x, x0 + r), x1 - r)
    cy = min(max(y, y0 + r), y1 - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def render(size: int) -> bytes:
    """RGBA-пиксели значка размера `size`×`size`, строка за строкой."""
    rows = bytearray()
    step = 1.0 / (size * SAMPLES)
    for py in range(size):
        for px in range(size):
            red = green = blue = alpha = 0.0
            for sy in range(SAMPLES):
                for sx in range(SAMPLES):
                    x = (px * SAMPLES + sx + 0.5) * step
                    y = (py * SAMPLES + sy + 0.5) * step
                    if not inside(x, y, *BACKGROUND):
                        continue
                    color = [top + (bottom - top) * y for top, bottom in zip(BG_TOP, BG_BOTTOM, strict=True)]
                    for *box, radius, opacity in BARS:
                        if inside(x, y, *box, radius):
                            color = [c + (cream - c) * opacity for c, cream in zip(color, CREAM, strict=True)]
                            break
                    red, green, blue, alpha = red + color[0], green + color[1], blue + color[2], alpha + 1
            n = SAMPLES * SAMPLES
            if alpha:
                rows += bytes((round(red / alpha), round(green / alpha), round(blue / alpha)))
            else:
                rows += b"\x00\x00\x00"
            rows.append(round(255 * alpha / n))
    return bytes(rows)


def png(size: int, rgba: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    stride = size * 4
    raw = b"".join(b"\x00" + rgba[i : i + stride] for i in range(0, len(rgba), stride))
    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def ico(images: dict[int, bytes]) -> bytes:
    """ICO из PNG-картинок (Windows Vista и новее читают PNG внутри ICO)."""
    out = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    for size, data in images.items():
        side = 0 if size >= 256 else size
        out += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    return out + b"".join(images.values())


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    images = {size: png(size, render(size)) for size in SIZES}
    (ASSETS / "newsagg.ico").write_bytes(ico(images))
    (ASSETS / "newsagg.png").write_bytes(images[256])
    print(f"Значок записан: {ASSETS}")


if __name__ == "__main__":
    main()
