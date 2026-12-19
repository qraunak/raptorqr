"""Tests for optional animated GIF export."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

pytest.importorskip("PIL.Image")

from raptorqr.gif import (
    create_qr_gif,
    matrix_to_image,
    normalize_delay_ms,
)


def sample_matrix(size: int = 5, seed: int = 0) -> list[list[bool]]:
    return [[((x * 3 + y * 5 + seed) % 7) < 3 for x in range(size)] for y in range(size)]


def test_normalize_delay_ms() -> None:
    assert normalize_delay_ms(100) == 100
    assert normalize_delay_ms(0) == 17
    assert normalize_delay_ms(10_000) == 500


def test_matrix_to_image_geometry_and_palette() -> None:
    matrix = sample_matrix()
    image = matrix_to_image(matrix, scale=2, quiet_zone=1)
    assert image.size == ((5 + 2) * 2, (5 + 2) * 2)
    assert image.mode == "P"
    palette = image.getpalette()
    assert palette is not None
    assert palette[:6] == [255, 255, 255, 0, 0, 0]

    # Top-left quiet zone is white (index 0), module (1,1) is mirrored at (2,2).
    assert image.getpixel((0, 0)) == 0
    expected = 1 if matrix[0][0] else 0
    assert image.getpixel((2, 2)) == expected


def test_invert_swaps_colours() -> None:
    matrix = sample_matrix()
    normal = matrix_to_image(matrix, scale=1, quiet_zone=0)
    inverted = matrix_to_image(matrix, scale=1, quiet_zone=0, invert=True)
    for y in range(5):
        for x in range(5):
            assert normal.getpixel((x, y)) != inverted.getpixel((x, y))


def test_create_gif_bytes_roundtrip() -> None:
    image_module = pytest.importorskip("PIL.Image")
    frames = [sample_matrix(seed=seed) for seed in range(3)]
    gif = create_qr_gif(frames, delay_ms=100, scale=2, quiet_zone=1)
    assert gif is not None
    assert gif[:6] in (b"GIF87a", b"GIF89a")

    image = image_module.open(io.BytesIO(gif))
    assert image.n_frames == 3
    assert image.size == ((5 + 2) * 2, (5 + 2) * 2)
    assert image.info.get("loop") == 0

    for index, matrix in enumerate(frames):
        image.seek(index)
        assert image.info.get("duration") == 100
        expected = matrix_to_image(matrix, scale=2, quiet_zone=1)
        assert image.convert("RGB").tobytes() == expected.convert("RGB").tobytes()


def test_create_gif_to_path(tmp_path: Path) -> None:
    image_module = pytest.importorskip("PIL.Image")
    target = tmp_path / "stream.gif"
    result = create_qr_gif([sample_matrix(seed=1), sample_matrix(seed=2)], target)
    assert result is None
    assert target.read_bytes()[:6] in (b"GIF87a", b"GIF89a")
    with image_module.open(target) as image:
        assert image.n_frames == 2


def test_create_gif_requires_frames() -> None:
    with pytest.raises(ValueError):
        create_qr_gif([])


def test_matrix_validation() -> None:
    with pytest.raises(ValueError):
        matrix_to_image([])
    with pytest.raises(ValueError):
        matrix_to_image([[True, False], [True]])
    with pytest.raises(ValueError):
        matrix_to_image([[True]], scale=0)
    with pytest.raises(ValueError):
        matrix_to_image([[True]], quiet_zone=-1)
