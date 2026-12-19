"""Animated GIF export for QR frame sequences.

Mirrors ``@raptorqr/core/gif/gif_render.ts``: full frames, a global two-colour
palette (white index 0, black index 1), per-frame delay and infinite looping.

Pillow is an optional dependency: install ``raptorqr[gif]``.
"""

from __future__ import annotations

import io
from collections.abc import Iterable, Sequence
from os import PathLike
from typing import BinaryIO, TypeAlias

try:
    from PIL import Image
except ImportError as exc:  # pragma: no cover - exercised only without Pillow
    raise ImportError(
        "GIF export requires Pillow. Install it with: pip install 'raptorqr[gif]'"
    ) from exc

QRMatrix: TypeAlias = Sequence[Sequence[bool]]

DEFAULT_DELAY_MS = 100
MIN_DELAY_MS = 17
MAX_DELAY_MS = 500
DEFAULT_SCALE = 3
DEFAULT_QUIET_ZONE = 4

#: White (quiet zone / light module) is index 0, black (dark module) index 1.
PALETTE = bytes([255, 255, 255, 0, 0, 0]) + bytes(256 * 3 - 6)


def normalize_delay_ms(delay_ms: float) -> int:
    """Clamp a frame delay to the upstream GIF worker's 17..500 ms range."""
    return min(MAX_DELAY_MS, max(MIN_DELAY_MS, round(delay_ms)))


def matrix_to_image(
    matrix: QRMatrix,
    scale: int = DEFAULT_SCALE,
    quiet_zone: int = DEFAULT_QUIET_ZONE,
    invert: bool = False,
) -> Image.Image:
    """Rasterize a QR module matrix to a two-colour palette image."""
    size = len(matrix)
    if size == 0 or any(len(row) != size for row in matrix):
        raise ValueError("QR matrix must be a non-empty square")
    if scale < 1:
        raise ValueError(f"Scale must be >= 1, got {scale}")
    if quiet_zone < 0:
        raise ValueError(f"Quiet zone must be >= 0, got {quiet_zone}")

    total = (size + quiet_zone * 2) * scale
    indices = bytearray(total * total)

    for module_row in range(size):
        row = bytearray(total)
        for module_col in range(size):
            value = 1 if bool(matrix[module_row][module_col]) != invert else 0
            start = (quiet_zone + module_col) * scale
            row[start : start + scale] = bytes((value,)) * scale
        start = ((quiet_zone + module_row) * scale) * total
        for repeat in range(scale):
            offset = start + repeat * total
            indices[offset : offset + total] = row

    image = Image.new("P", (total, total), 0)
    image.putpalette(PALETTE)
    image.putdata(indices)
    return image


def create_qr_gif(
    frames: Iterable[QRMatrix],
    output: str | PathLike[str] | BinaryIO | None = None,
    delay_ms: int = DEFAULT_DELAY_MS,
    scale: int = DEFAULT_SCALE,
    quiet_zone: int = DEFAULT_QUIET_ZONE,
    invert: bool = False,
    loop: int = 0,
) -> bytes | None:
    """Write an animated GIF of QR matrices.

    Returns the GIF bytes when ``output`` is ``None``; otherwise writes to the
    path or binary file object and returns ``None``.
    """
    images = [
        matrix_to_image(frame, scale=scale, quiet_zone=quiet_zone, invert=invert)
        for frame in frames
    ]
    if not images:
        raise ValueError("At least one frame is required")

    delay = normalize_delay_ms(delay_ms)
    first, *rest = images

    def save(target: str | PathLike[str] | BinaryIO) -> None:
        first.save(
            target,
            format="GIF",
            save_all=True,
            append_images=rest,
            duration=delay,
            loop=loop,
            disposal=2,
            optimize=False,
        )

    if output is not None:
        save(output)
        return None

    buffer = io.BytesIO()
    save(buffer)
    return buffer.getvalue()
