"""Tests for the segno-backed QR matrix encoder."""

from __future__ import annotations

import pytest

from raptorqr.qr import (
    ECC_LEVELS,
    QRError,
    encode_qr_matrix,
    max_byte_capacity,
    module_count,
    normalize_ecc,
    normalize_version,
)


def render_matrix(matrix: list[list[bool]], scale: int = 4, quiet_zone: int = 4):
    image_module = pytest.importorskip("PIL.Image")
    size = len(matrix)
    total = (size + 2 * quiet_zone) * scale
    image = image_module.new("L", (total, total), 255)
    pixels = image.load()
    for y, row in enumerate(matrix):
        for x, dark in enumerate(row):
            if not dark:
                continue
            for dy in range(scale):
                for dx in range(scale):
                    pixels[(quiet_zone + x) * scale + dx, (quiet_zone + y) * scale + dy] = 0
    return image


@pytest.mark.parametrize(
    ("version", "ecc", "expected"),
    [
        (10, "L", 271),
        (10, "M", 213),
        (10, "Q", 151),
        (10, "H", 119),
        (20, "L", 858),
        (20, "M", 666),
        (30, "Q", 982),
        (40, "H", 1273),
    ],
)
def test_capacity_matches_reference_table(version: int, ecc: str, expected: int) -> None:
    assert max_byte_capacity(version, ecc) == expected


def test_version_and_ecc_validation() -> None:
    assert normalize_version(10) == 10
    assert normalize_ecc("m") == "M"
    for bad_version in (0, 41, -1):
        with pytest.raises(QRError):
            normalize_version(bad_version)
    with pytest.raises(QRError):
        normalize_ecc("X")
    assert module_count(10) == 57
    assert ECC_LEVELS == ("L", "M", "Q", "H")


def test_matrix_shape_and_types() -> None:
    matrix = encode_qr_matrix(b"shape test", 10, "M")
    assert len(matrix) == 57
    assert all(len(row) == 57 for row in matrix)
    assert all(isinstance(module, bool) for row in matrix for module in row)


def test_exact_capacity_accepted_and_overflow_rejected() -> None:
    capacity = max_byte_capacity(10, "M")
    matrix = encode_qr_matrix(bytes(capacity), 10, "M")
    assert len(matrix) == 57
    with pytest.raises(QRError):
        encode_qr_matrix(bytes(capacity + 1), 10, "M")


def test_binary_bytes_survive_qr_roundtrip() -> None:
    zxingcpp = pytest.importorskip("zxingcpp")
    pytest.importorskip("PIL.Image")

    data = bytes([0x80, 0xFF, 0x00, 0x51, 0x7F, 0xC3, 0xA9]) + b"binary payload" * 4
    matrix = encode_qr_matrix(data, 10, "M")
    result = zxingcpp.read_barcode(render_matrix(matrix))
    assert result is not None
    assert bytes(result.bytes) == data


@pytest.mark.parametrize("version", [10, 15, 20, 25])
def test_roundtrip_across_versions(version: int) -> None:
    zxingcpp = pytest.importorskip("zxingcpp")
    pytest.importorskip("PIL.Image")

    data = bytes((index * 7 + 3) & 0xFF for index in range(100))
    matrix = encode_qr_matrix(data, version, "L")
    assert len(matrix) == module_count(version)
    result = zxingcpp.read_barcode(render_matrix(matrix, scale=3))
    assert result is not None
    assert bytes(result.bytes) == data
