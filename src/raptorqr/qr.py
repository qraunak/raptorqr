"""QR matrix encoding with segno, forced to raw byte mode.

The RaptorQR transport carries arbitrary binary packets, so the QR symbol must
be encoded in byte mode at an exact version/ECC level.  ``segno`` is used with
``mode="byte"`` and ``boost_error=False``; the capacity math mirrors
``@raptorqr/core/qr/qr_encode.ts`` (byte-mode overhead 4 + character count bits).
"""

from __future__ import annotations

from typing import Literal, TypeAlias, cast

import segno
from segno import consts

EccLevel: TypeAlias = Literal["L", "M", "Q", "H"]
ECC_LEVELS: tuple[EccLevel, ...] = ("L", "M", "Q", "H")
MIN_QR_VERSION = 1
MAX_QR_VERSION = 40

_ECC_CONSTANTS = {
    "L": consts.ERROR_LEVEL_L,
    "M": consts.ERROR_LEVEL_M,
    "Q": consts.ERROR_LEVEL_Q,
    "H": consts.ERROR_LEVEL_H,
}


class QRError(ValueError):
    """Raised when QR parameters are invalid or the data does not fit."""


def normalize_version(version: int) -> int:
    """Validate a QR version (1..40)."""
    if not isinstance(version, int) or not MIN_QR_VERSION <= version <= MAX_QR_VERSION:
        raise QRError(f"QR version must be an integer in 1..40, got {version!r}")
    return version


def normalize_ecc(ecc: str) -> EccLevel:
    """Validate and normalize an ECC level (``L``/``M``/``Q``/``H``)."""
    normalized = str(ecc).upper()
    for level in ECC_LEVELS:
        if normalized == level:
            return level
    raise QRError(f"ECC level must be one of L, M, Q, H, got {ecc!r}")


def module_count(version: int) -> int:
    """Number of modules per side for a QR version."""
    return 4 * normalize_version(version) + 17


def max_byte_capacity(version: int, ecc: EccLevel | str = "M") -> int:
    """Maximum bytes storable in byte mode (upstream capacity formula)."""
    normalized_version = normalize_version(version)
    normalized_ecc = normalize_ecc(ecc)
    capacity_table = cast("dict[int, dict[int, int]]", consts.SYMBOL_CAPACITY)
    capacity_bits = capacity_table[normalized_version][_ECC_CONSTANTS[normalized_ecc]]
    char_count_bits = 8 if normalized_version <= 9 else 16
    return max(0, (capacity_bits - (4 + char_count_bits)) // 8)


def encode_qr_matrix(
    data: bytes,
    version: int = 10,
    ecc: EccLevel | str = "M",
) -> list[list[bool]]:
    """Encode ``data`` as a QR module matrix (``True`` = dark module).

    The version and ECC level are exact: segno never chooses a different
    version or boosts the error correction level.
    """
    normalized_version = normalize_version(version)
    normalized_ecc = normalize_ecc(ecc)
    capacity = max_byte_capacity(normalized_version, normalized_ecc)
    if len(data) > capacity:
        raise QRError(
            f"{len(data)} bytes do not fit in a V{normalized_version}-{normalized_ecc} "
            f"QR symbol (byte-mode capacity {capacity})"
        )

    try:
        symbol = segno.make(
            data,
            version=normalized_version,
            error=normalized_ecc,
            mode="byte",
            boost_error=False,
        )
    except segno.DataOverflowError as exc:  # pragma: no cover - guarded by capacity check
        raise QRError(str(exc)) from exc

    matrix = [[bool(module) for module in row] for row in symbol.matrix]
    expected = module_count(normalized_version)
    if len(matrix) != expected or any(len(row) != expected for row in matrix):
        raise QRError(
            f"segno returned a {len(matrix)}x{len(matrix[0]) if matrix else 0} matrix, "
            f"expected {expected}x{expected}"
        )
    return matrix
