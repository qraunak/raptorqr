"""Unit tests for the core wire codec."""

from __future__ import annotations

import hashlib
import random

import pytest

from raptorqr import (
    Decoder,
    PacketHeader,
    ProtocolError,
    crc32c,
    decode_frames,
    deflate_raw,
    inflate_raw,
    pack_frame,
    pack_metadata,
    packetize,
    parse_frame,
    parse_header,
    postprocess_payload,
    preprocess_payload,
    serialize_header,
    unpack_metadata,
)
from raptorqr.fec import FECError, derive_oti, wheel_symbol_size


def test_crc32c_known_vector() -> None:
    assert crc32c(b"123456789") == 0xE3069283


def test_header_bit_layout() -> None:
    header = PacketHeader(
        generation_index=1,
        total_generations=2,
        symbol_index=31,
        is_text=True,
        is_last_generation=True,
        compressed=True,
        data_length=0x010203,
    )
    encoded = serialize_header(header)
    assert encoded[0] == 0x51
    expected_word = 1 | (2 << 12) | (31 << 24) | (1 << 29) | (1 << 30) | (1 << 31)
    assert int.from_bytes(encoded[1:5], "little") == expected_word
    assert encoded[5:8] == b"\x03\x02\x01"
    assert parse_header(encoded) == header


def test_header_rejects_bad_magic_and_short_input() -> None:
    with pytest.raises(ProtocolError):
        parse_header(b"\x00" + bytes(7))
    with pytest.raises(ProtocolError):
        parse_header(b"\x51\x00")


def test_frame_roundtrip_and_crc() -> None:
    header = PacketHeader(symbol_index=31, data_length=5)
    frame = pack_frame(header, b"hello")
    packet = parse_frame(frame)
    assert packet.header == header
    assert packet.payload == b"hello"

    corrupted = bytearray(frame)
    corrupted[8] ^= 0xFF
    with pytest.raises(ProtocolError):
        parse_frame(bytes(corrupted))


def test_metadata_envelope_roundtrip() -> None:
    wrapped = pack_metadata(b"payload", "dir/file.json", "application/json")
    assert wrapped == b"\x0ddir/file.json\x10application/jsonpayload"
    parsed = unpack_metadata(wrapped)
    assert parsed is not None
    assert parsed.filename == "dir/file.json"
    assert parsed.mime_type == "application/json"
    assert parsed.data == b"payload"


def test_metadata_defaults_and_truncation() -> None:
    wrapped = pack_metadata(b"x", "a" * 300)
    assert wrapped[0] == 255
    assert b"application/octet-stream" in wrapped


def test_metadata_lenient_parse_rules() -> None:
    assert unpack_metadata(b"") is None
    assert unpack_metadata(b"\x05ab") is None
    parsed = unpack_metadata(b"\x00\x00rest")
    assert parsed is not None
    assert parsed.filename == ""
    assert parsed.mime_type == ""
    assert parsed.data == b"rest"


def test_preprocess_threshold_and_strictly_smaller() -> None:
    # Exactly 64 bytes: compression is never attempted.
    exact = preprocess_payload(b"\x00" * 64, True, True)
    assert exact.is_compressed is False

    # 65 highly compressible bytes: used.
    compressible = preprocess_payload(b"\x00" * 65, True, True)
    assert compressible.is_compressed is True
    assert inflate_raw(compressible.data) == b"\x00" * 65

    # 256 pseudo-random bytes: compressed form is not smaller, so it is kept raw.
    noise = bytes(hashlib.sha256(index.to_bytes(2, "big")).digest()[0] for index in range(256))
    incompressible = preprocess_payload(noise, True, True)
    assert incompressible.is_compressed is False
    assert incompressible.data == noise


def test_preprocess_metadata_is_compressed_with_payload() -> None:
    data = b'{"key": "value"}' * 100
    result = preprocess_payload(data, False, True, "notes.json", "application/json")
    assert result.is_compressed is True
    decoded = postprocess_payload(result.data, False, True)
    assert decoded.data == data
    assert decoded.filename == "notes.json"
    assert decoded.mime_type == "application/json"


@pytest.mark.parametrize(
    ("is_text", "compress", "filename", "mime_type"),
    [
        (True, True, None, None),
        (False, True, "notes.json", "application/json"),
        (False, False, "blob.bin", "application/octet-stream"),
    ],
)
def test_roundtrip_with_loss(
    is_text: bool, compress: bool, filename: str | None, mime_type: str | None
) -> None:
    if is_text:
        data = ("round trip text ✓ " * 40).encode()
    else:
        data = bytes((index * 37 + 11) & 0xFF for index in range(4096))

    result = packetize(
        data,
        is_text=is_text,
        compress=compress,
        filename=filename,
        mime_type=mime_type,
        repair_percent=30,
    )
    assert result.symbol_size <= 201
    assert all(len(parse_frame(frame).payload) == result.symbol_size for frame in result.frames)

    frames = list(result.frames)
    random.Random(7).shuffle(frames)
    kept = [frame for index, frame in enumerate(frames) if index % 10 < 8]
    decoded = decode_frames(kept)
    assert decoded is not None
    assert decoded.data == data
    assert decoded.is_text is is_text
    if not is_text:
        assert decoded.filename == filename
        assert decoded.mime_type == mime_type


def test_decoder_ignores_duplicates() -> None:
    result = packetize(b"duplicate me " * 20, is_text=True)
    decoder = Decoder()
    outputs = [decoder.push(frame) for frame in result.frames]
    for frame in result.frames:
        assert decoder.push(frame) is None
    assert any(output is not None for output in outputs)
    assert decoder.duplicates == len(result.frames)


def test_decoder_rejects_mixed_streams() -> None:
    first = packetize(b"first " * 20, is_text=True)
    second = packetize(b"second " * 40, is_text=True)
    decoder = Decoder()
    decoder.push(first.frames[0])
    with pytest.raises(ProtocolError):
        decoder.push(second.frames[0])


def test_decoder_rejects_legacy_symbol_index() -> None:
    frame = pack_frame(PacketHeader(symbol_index=0, data_length=4), b"data")
    with pytest.raises(ProtocolError):
        Decoder().push(frame)


def test_empty_input_rejected() -> None:
    with pytest.raises(FECError):
        packetize(b"")


def test_mtu_validation() -> None:
    with pytest.raises(FECError):
        packetize(b"data", max_transport_payload_size=4)


def test_symbol_size_never_exceeds_mtu() -> None:
    for mtu in (5, 10, 60, 64, 65, 68, 100, 201, 846, 2000):
        symbol = wheel_symbol_size(mtu)
        assert symbol + 4 <= mtu


def test_derive_oti_matches_reference_geometry() -> None:
    oti = derive_oti(12 * 1024 * 1024, 192)
    assert oti.symbol_size == 192
    assert oti.source_blocks == 2
    assert oti.sub_blocks == 1
    assert oti.alignment == 8

    # Forces the multi-sub-block path at the wheel's 10 MiB memory budget.
    oti = derive_oti(55_000 * 192, 192)
    assert oti.symbol_size == 192
    assert oti.source_blocks == 1
    assert oti.sub_blocks == 2


def test_multi_sub_block_roundtrip() -> None:
    symbol = wheel_symbol_size(201)
    size = 55_000 * symbol
    assert derive_oti(size, symbol).sub_blocks == 2
    data = bytes((index * 31 + 7) & 0xFF for index in range(size))

    result = packetize(data, is_text=True, compress=False, repair_percent=2)
    decoded = decode_frames(result.frames)
    assert decoded is not None
    assert decoded.data == data


def test_deflate_helpers_are_raw() -> None:
    compressed = deflate_raw(b"raw deflate" * 20)
    # Raw DEFLATE has no zlib header; zlib-wrapped data starts with 0x78.
    assert compressed[0] != 0x78
    assert inflate_raw(compressed) == b"raw deflate" * 20
