"""CRC-32C (Castagnoli) packet integrity helpers.

The wire format stores the CRC as a little-endian uint32 covering the 8-byte
packet header plus the payload.  ``google-crc32c`` implements exactly the
Castagnoli polynomial used by the upstream TypeScript table implementation.
"""

from __future__ import annotations

import struct
from typing import cast

import google_crc32c


def crc32c(data: bytes) -> int:
    """Return the CRC-32C (Castagnoli) checksum of ``data`` as an unsigned int."""
    return cast(int, google_crc32c.value(data))


def pack_crc32c(data: bytes) -> bytes:
    """Return the CRC-32C of ``data`` as a 4-byte little-endian trailer."""
    return struct.pack("<I", crc32c(data))


def verify_crc32c(data: bytes, expected: int | bytes) -> bool:
    """Check ``data`` against a stored CRC.

    ``expected`` may be the unsigned integer or the raw 4-byte little-endian
    trailer found on the wire.
    """
    if isinstance(expected, bytes):
        if len(expected) != 4:
            raise ValueError(f"CRC trailer must be 4 bytes, got {len(expected)}")
        expected = struct.unpack("<I", expected)[0]
    return crc32c(data) == expected
