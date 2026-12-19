"""raptorqr: wire-compatible Python port of the RaptorQR transfer protocol."""

from __future__ import annotations

from .checksum import crc32c, pack_crc32c, verify_crc32c
from .fec import (
    DEFAULT_RAPTORQ_REPAIR_PERCENT,
    FECError,
    RaptorQDecoder,
    RaptorQEncoded,
    encode_raptorq,
)
from .preprocess import (
    DecodedPayload,
    Metadata,
    PreprocessResult,
    deflate_raw,
    inflate_raw,
    pack_metadata,
    postprocess_payload,
    preprocess_payload,
    unpack_metadata,
)
from .protocol import (
    CRC32C_SIZE,
    HEADER_SIZE,
    MAGIC_BYTE,
    PACKET_OVERHEAD,
    RAPTORQ_SYMBOL_INDEX,
    Decoder,
    Packet,
    PacketHeader,
    PacketizeResult,
    ProtocolError,
    decode_frames,
    pack_frame,
    packet_codec,
    packetize,
    parse_frame,
    parse_header,
    serialize_header,
)

__version__ = "0.1.0"

__all__ = [
    "CRC32C_SIZE",
    "DEFAULT_RAPTORQ_REPAIR_PERCENT",
    "HEADER_SIZE",
    "MAGIC_BYTE",
    "PACKET_OVERHEAD",
    "RAPTORQ_SYMBOL_INDEX",
    "DecodedPayload",
    "Decoder",
    "FECError",
    "Metadata",
    "Packet",
    "PacketHeader",
    "PacketizeResult",
    "PreprocessResult",
    "ProtocolError",
    "RaptorQDecoder",
    "RaptorQEncoded",
    "crc32c",
    "decode_frames",
    "deflate_raw",
    "encode_raptorq",
    "inflate_raw",
    "pack_crc32c",
    "pack_frame",
    "pack_metadata",
    "packet_codec",
    "packetize",
    "parse_frame",
    "parse_header",
    "postprocess_payload",
    "preprocess_payload",
    "serialize_header",
    "unpack_metadata",
    "verify_crc32c",
]
