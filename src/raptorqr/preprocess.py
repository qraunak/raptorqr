"""Payload preprocessing: metadata envelope and raw DEFLATE.

Mirrors ``@raptorqr/core/sender/preprocess_payload.ts`` and
``@raptorqr/core/preprocess/compress.ts``:

1. File payloads with a filename are wrapped in a length-prefixed envelope::

       u8 nameLen | name (UTF-8) | u8 mimeLen | mime (UTF-8) | data

   Both lengths are capped at 255 bytes.  Text payloads are never wrapped.
2. The wrapped bytes are compressed with raw DEFLATE (RFC 1951) when
   compression is enabled, the wrapped payload is longer than 64 bytes, and
   the compressed form is strictly smaller.
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass

MIN_COMPRESS_LENGTH = 64
DEFAULT_MIME_TYPE = "application/octet-stream"
MAX_METADATA_FIELD = 255


@dataclass(frozen=True)
class PreprocessResult:
    """Preprocessed payload plus the metadata carried in every packet header."""

    data: bytes
    data_length: int
    is_compressed: bool


@dataclass(frozen=True)
class Metadata:
    """Filename/MIME envelope parsed from a decoded file payload."""

    filename: str
    mime_type: str
    data: bytes


@dataclass(frozen=True)
class DecodedPayload:
    """Fully decoded transfer payload after FEC, inflation and envelope parsing."""

    data: bytes
    is_text: bool
    text: str | None
    filename: str | None
    mime_type: str | None


def deflate_raw(data: bytes, level: int = 6) -> bytes:
    """Compress ``data`` with raw DEFLATE (no zlib/gzip wrapper)."""
    compressor = zlib.compressobj(level, zlib.DEFLATED, -15)
    return compressor.compress(data) + compressor.flush()


def inflate_raw(data: bytes) -> bytes:
    """Decompress raw DEFLATE data (RFC 1951)."""
    return zlib.decompress(data, -15)


def pack_metadata(data: bytes, filename: str, mime_type: str | None = None) -> bytes:
    """Wrap ``data`` in the RaptorQR filename/MIME envelope."""
    name_bytes = filename.encode("utf-8")
    mime_bytes = (mime_type or DEFAULT_MIME_TYPE).encode("utf-8")
    name_len = min(len(name_bytes), MAX_METADATA_FIELD)
    mime_len = min(len(mime_bytes), MAX_METADATA_FIELD)
    return (
        bytes((name_len,))
        + name_bytes[:name_len]
        + bytes((mime_len,))
        + mime_bytes[:mime_len]
        + data
    )


def unpack_metadata(data: bytes) -> Metadata | None:
    """Parse the envelope, mirroring the upstream receiver's lenient rules.

    Returns ``None`` when the bytes cannot contain a structurally valid
    envelope.  Note that upstream attempts this parse for every non-text
    payload, even one that was never wrapped.
    """
    if len(data) < 2:
        return None
    name_len = data[0]
    if len(data) < 2 + name_len:
        return None
    mime_len = data[1 + name_len]
    meta_end = 2 + name_len + mime_len
    if len(data) < meta_end:
        return None
    filename = data[1 : 1 + name_len].decode("utf-8", errors="replace")
    mime_type = data[2 + name_len : meta_end].decode("utf-8", errors="replace")
    return Metadata(filename=filename, mime_type=mime_type, data=data[meta_end:])


def preprocess_payload(
    data: bytes,
    is_text: bool,
    compress: bool,
    filename: str | None = None,
    mime_type: str | None = None,
) -> PreprocessResult:
    """Apply the upstream metadata wrapping and compression heuristic."""
    wrapped = pack_metadata(data, filename, mime_type) if not is_text and filename else bytes(data)

    if compress and len(wrapped) > MIN_COMPRESS_LENGTH:
        compressed = deflate_raw(wrapped)
        if len(compressed) < len(wrapped):
            return PreprocessResult(
                data=compressed,
                data_length=len(compressed),
                is_compressed=True,
            )

    return PreprocessResult(data=wrapped, data_length=len(wrapped), is_compressed=False)


def postprocess_payload(
    data: bytes,
    is_text: bool,
    is_compressed: bool,
) -> DecodedPayload:
    """Reverse :func:`preprocess_payload` exactly like the upstream receiver."""
    final_data = inflate_raw(data) if is_compressed else bytes(data)

    if is_text:
        return DecodedPayload(
            data=final_data,
            is_text=True,
            text=final_data.decode("utf-8", errors="replace"),
            filename=None,
            mime_type=None,
        )

    metadata = unpack_metadata(final_data)
    if metadata is not None:
        return DecodedPayload(
            data=metadata.data,
            is_text=False,
            text=None,
            filename=metadata.filename or None,
            mime_type=metadata.mime_type or None,
        )

    return DecodedPayload(
        data=final_data,
        is_text=False,
        text=None,
        filename=None,
        mime_type=None,
    )
