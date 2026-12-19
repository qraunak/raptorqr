"""Transport framing and high-level packetizer/decoder.

Mirrors the upstream ``@raptorqr/core`` protocol module:

* 8-byte fixed header: magic ``0x51``, little-endian packed word, 24-bit
  little-endian data length;
* payload;
* 4-byte little-endian CRC-32C over header + payload.

The modern RaptorQ path uses the reserved ``symbolIndex = 31`` sentinel.
Deprecated JS RLNC symbol indexes are recognized but not decoded.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from .checksum import pack_crc32c, verify_crc32c
from .fec import (
    DEFAULT_RAPTORQ_REPAIR_PERCENT,
    FECError,
    RaptorQDecoder,
    encode_raptorq,
)
from .preprocess import DecodedPayload, postprocess_payload, preprocess_payload

MAGIC_BYTE = 0x51
HEADER_SIZE = 8
CRC32C_SIZE = 4
PACKET_OVERHEAD = HEADER_SIZE + CRC32C_SIZE
RAPTORQ_SYMBOL_INDEX = 31
MAX_DATA_LENGTH = 0xFF_FFFF

FLAG_IS_TEXT = 1 << 0
FLAG_LAST_GENERATION = 1 << 1
FLAG_COMPRESSED = 1 << 2

_GENERATION_MASK = 0xFFF
_SYMBOL_MASK = 0x1F


class ProtocolError(ValueError):
    """Raised for malformed frames or unsupported packet codecs."""


@dataclass(frozen=True)
class PacketHeader:
    """Decoded 8-byte transport header."""

    generation_index: int = 0
    total_generations: int = 0
    symbol_index: int = 0
    is_text: bool = False
    is_last_generation: bool = False
    compressed: bool = False
    data_length: int = 0


@dataclass(frozen=True)
class Packet:
    """A parsed frame: header plus payload (CRC already verified)."""

    header: PacketHeader
    payload: bytes


@dataclass(frozen=True)
class PacketizeResult:
    """Frames produced from an input object plus index metadata."""

    frames: list[bytes]
    source_packet_indices: list[int]
    repair_packet_indices: list[int]
    data_length: int
    is_text: bool
    is_compressed: bool
    symbol_size: int
    total_generations: int


def _pack_word(header: PacketHeader) -> int:
    word = header.generation_index & _GENERATION_MASK
    word |= (header.total_generations & _GENERATION_MASK) << 12
    word |= (header.symbol_index & _SYMBOL_MASK) << 24
    word |= (1 if header.is_text else 0) << 29
    word |= (1 if header.is_last_generation else 0) << 30
    word |= (1 if header.compressed else 0) << 31
    return word & 0xFFFFFFFF


def _unpack_word(word: int) -> PacketHeader:
    return PacketHeader(
        generation_index=word & _GENERATION_MASK,
        total_generations=(word >> 12) & _GENERATION_MASK,
        symbol_index=(word >> 24) & _SYMBOL_MASK,
        is_text=bool((word >> 29) & 1),
        is_last_generation=bool((word >> 30) & 1),
        compressed=bool((word >> 31) & 1),
    )


def serialize_header(header: PacketHeader) -> bytes:
    """Serialize a :class:`PacketHeader` to its 8-byte wire form."""
    if not 0 <= header.data_length <= MAX_DATA_LENGTH:
        raise ProtocolError(f"data_length out of range: {header.data_length}")
    return (
        bytes((MAGIC_BYTE,))
        + struct.pack("<I", _pack_word(header))
        + header.data_length.to_bytes(3, "little")
    )


def parse_header(data: bytes) -> PacketHeader:
    """Parse an 8-byte header, rejecting a bad magic byte."""
    if len(data) < HEADER_SIZE:
        raise ProtocolError(f"Packet too short for header: {len(data)} bytes, need {HEADER_SIZE}")
    if data[0] != MAGIC_BYTE:
        raise ProtocolError(f"Invalid magic byte: expected 0x51, got 0x{data[0]:02x}")
    word = struct.unpack_from("<I", data, 1)[0]
    data_length = int.from_bytes(data[5:8], "little")
    parsed = _unpack_word(word)
    return PacketHeader(
        generation_index=parsed.generation_index,
        total_generations=parsed.total_generations,
        symbol_index=parsed.symbol_index,
        is_text=parsed.is_text,
        is_last_generation=parsed.is_last_generation,
        compressed=parsed.compressed,
        data_length=data_length,
    )


def pack_frame(header: PacketHeader, payload: bytes) -> bytes:
    """Serialize a complete frame (header + payload + CRC-32C trailer)."""
    header_bytes = serialize_header(header)
    body = header_bytes + payload
    return body + pack_crc32c(body)


def parse_frame(frame: bytes) -> Packet:
    """Parse and CRC-check a complete frame."""
    if len(frame) < PACKET_OVERHEAD:
        raise ProtocolError(
            f"Packet too short: {len(frame)} bytes, need at least {PACKET_OVERHEAD}"
        )
    header = parse_header(frame)
    payload = frame[HEADER_SIZE:-CRC32C_SIZE]
    stored_crc = frame[-CRC32C_SIZE:]
    if not verify_crc32c(frame[:-CRC32C_SIZE], stored_crc):
        raise ProtocolError("CRC32C mismatch")
    return Packet(header=header, payload=payload)


def packet_codec(header: PacketHeader) -> str:
    """Return ``wasm-raptorq`` for RaptorQ frames, else ``js-rlnc``."""
    return "wasm-raptorq" if header.symbol_index == RAPTORQ_SYMBOL_INDEX else "js-rlnc"


def packetize(
    data: bytes,
    is_text: bool = False,
    compress: bool = True,
    filename: str | None = None,
    mime_type: str | None = None,
    max_transport_payload_size: int = 201,
    repair_percent: int = DEFAULT_RAPTORQ_REPAIR_PERCENT,
) -> PacketizeResult:
    """Preprocess and FEC-encode ``data`` into upstream-compatible frames."""
    preprocessed = preprocess_payload(data, is_text, compress, filename, mime_type)
    if preprocessed.data_length > MAX_DATA_LENGTH:
        raise ProtocolError(
            "Preprocessed payload is too large for the 24-bit header field: "
            f"{preprocessed.data_length} > {MAX_DATA_LENGTH}"
        )
    encoded = encode_raptorq(
        preprocessed.data,
        max_transport_payload_size=max_transport_payload_size,
        repair_percent=repair_percent,
    )

    frames: list[bytes] = []
    last_index = len(encoded.packets) - 1
    for index, payload in enumerate(encoded.packets):
        header = PacketHeader(
            generation_index=0,
            total_generations=min(len(encoded.packets), _GENERATION_MASK),
            symbol_index=RAPTORQ_SYMBOL_INDEX,
            is_text=is_text,
            is_last_generation=index == last_index,
            compressed=preprocessed.is_compressed,
            data_length=preprocessed.data_length,
        )
        frames.append(pack_frame(header, payload))

    return PacketizeResult(
        frames=frames,
        source_packet_indices=encoded.source_packet_indices,
        repair_packet_indices=encoded.repair_packet_indices,
        data_length=preprocessed.data_length,
        is_text=is_text,
        is_compressed=preprocessed.is_compressed,
        symbol_size=encoded.symbol_size,
        total_generations=encoded.total_generations,
    )


class Decoder:
    """Stateful frame decoder mirroring the upstream RaptorQ receiver.

    Packets may arrive in any order and duplicates are ignored (keyed by the
    4-byte RaptorQ Payload ID).
    """

    def __init__(self) -> None:
        self._fec: RaptorQDecoder | None = None
        self._seen: set[bytes] = set()
        self._data_length: int | None = None
        self._payload_size: int | None = None
        self._is_text = False
        self._is_compressed = False
        self.frames_received = 0
        self.duplicates = 0

    @property
    def data_length(self) -> int | None:
        """Preprocessed payload length announced in the header."""
        return self._data_length

    @property
    def payload_size(self) -> int | None:
        """RaptorQ transport payload size (MTU) of the stream."""
        return self._payload_size

    @property
    def unique_packets(self) -> int:
        """Number of distinct RaptorQ packets accepted so far."""
        return len(self._seen)

    def push(self, frame: bytes) -> DecodedPayload | None:
        """Feed one frame; return the decoded payload once enough arrived."""
        packet = parse_frame(frame)
        header = packet.header
        self.frames_received += 1

        if packet_codec(header) != "wasm-raptorq":
            raise ProtocolError(
                f"Unsupported packet codec: symbol index {header.symbol_index} "
                "(deprecated JS RLNC is not supported)"
            )
        if header.data_length <= 0:
            raise ProtocolError("RaptorQ frame announces an empty transfer")

        if self._fec is None:
            self._data_length = header.data_length
            self._payload_size = len(packet.payload)
            self._fec = RaptorQDecoder(header.data_length, len(packet.payload))
        else:
            if header.data_length != self._data_length:
                raise ProtocolError(
                    f"dataLength changed from {self._data_length} to {header.data_length}"
                )
            if len(packet.payload) != self._payload_size:
                raise ProtocolError(
                    f"RaptorQ payload size changed from {self._payload_size} "
                    f"to {len(packet.payload)} bytes"
                )

        self._is_text = header.is_text
        self._is_compressed = header.compressed

        payload_id = packet.payload[:4]
        if payload_id in self._seen:
            self.duplicates += 1
            return None
        self._seen.add(payload_id)

        try:
            preprocessed = self._fec.push(packet.payload)
        except FECError as exc:
            raise ProtocolError(str(exc)) from exc
        if preprocessed is None:
            return None

        return postprocess_payload(preprocessed, self._is_text, self._is_compressed)


def decode_frames(frames: list[bytes]) -> DecodedPayload | None:
    """Decode a finite frame list, returning ``None`` if incomplete."""
    decoder = Decoder()
    result: DecodedPayload | None = None
    for frame in frames:
        decoded = decoder.push(frame)
        if decoded is not None:
            result = decoded
    return result
