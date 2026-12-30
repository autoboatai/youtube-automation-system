#!/usr/bin/env python3
"""Generate simple PNG app icons using only the Python standard library."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path


def _chunk(kind: bytes, data: bytes) -> bytes:
    checksum = zlib.crc32(kind + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", checksum)


def _png(size: int) -> bytes:
    background = (16, 24, 39, 255)
    blue = (96, 165, 250, 255)
    green = (74, 222, 128, 255)
    rows = bytearray()
    bars = (
        (0.25, 0.60, 0.70),
        (0.38, 0.48, 0.70),
        (0.51, 0.36, 0.70),
        (0.64, 0.24, 0.70),
    )
    for y in range(size):
        rows.append(0)
        for x in range(size):
            nx, ny = x / size, y / size
            color = background
            for center_x, top, bottom in bars:
                if center_x - 0.045 <= nx <= center_x + 0.045 and top <= ny <= bottom:
                    color = green
            for point_x, point_y in ((0.22, 0.68), (0.39, 0.55), (0.56, 0.42), (0.73, 0.27)):
                distance = ((nx - point_x) ** 2 + (ny - point_y) ** 2) ** 0.5
                if distance <= 0.018:
                    color = blue
            if 0.69 <= nx <= 0.79 and 0.22 <= ny <= 0.32:
                color = blue
            rows.extend(color)

    header = struct.pack(">2I5B", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(bytes(rows), level=9))
        + _chunk(b"IEND", b"")
    )


def main() -> None:
    output = Path(__file__).resolve().parents[1] / "web" / "icons"
    output.mkdir(parents=True, exist_ok=True)
    for size in (192, 512):
        (output / f"icon-{size}.png").write_bytes(_png(size))


if __name__ == "__main__":
    main()
