"""Tests for the optional QR decoding extra."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

pytest.importorskip("zxingcpp")
pytest.importorskip("PIL.Image")

from raptorqr import packetize
from raptorqr.decode import (
    DecodeError,
    IncompleteTransferError,
    decode_source,
    decode_stream,
    read_qr_bytes,
)
from raptorqr.gif import create_qr_gif, matrix_to_image
from raptorqr.qr import encode_qr_matrix


def build_gif(
    data: bytes,
    path: Path,
    *,
    is_text: bool = False,
    filename: str | None = None,
    mime_type: str | None = None,
    limit: int | None = None,
) -> None:
    result = packetize(
        data,
        is_text=is_text,
        compress=True,
        filename=filename,
        mime_type=mime_type,
        repair_percent=20,
    )
    frames = result.frames[:limit] if limit is not None else result.frames
    matrices = [encode_qr_matrix(frame, 10, "M") for frame in frames]
    create_qr_gif(matrices, path, delay_ms=100, scale=4)


def test_gif_roundtrip_text(tmp_path: Path) -> None:
    target = tmp_path / "text.gif"
    build_gif(b"hello decode roundtrip", target, is_text=True)
    decoded = decode_source(target)
    assert decoded.data == b"hello decode roundtrip"
    assert decoded.is_text
    assert decoded.text == "hello decode roundtrip"
    assert decoded.filename is None


def test_gif_roundtrip_file_with_metadata(tmp_path: Path) -> None:
    data = bytes(range(256)) * 8
    target = tmp_path / "blob.gif"
    build_gif(data, target, filename="blob.bin", mime_type="application/octet-stream")
    decoded = decode_source(target)
    assert decoded.data == data
    assert not decoded.is_text
    assert decoded.filename == "blob.bin"
    assert decoded.mime_type == "application/octet-stream"


def test_gif_roundtrip_stream(tmp_path: Path) -> None:
    target = tmp_path / "stream.gif"
    build_gif(b"stream decode", target, is_text=True)
    with target.open("rb") as stream:
        decoded = decode_stream(stream)
    assert decoded.data == b"stream decode"


def test_directory_of_png_frames(tmp_path: Path) -> None:
    data = b'{"directory": true}' * 40
    result = packetize(
        data,
        compress=True,
        filename="notes.json",
        mime_type="application/json",
        repair_percent=20,
    )
    frames_dir = tmp_path / "frames"
    frames_dir.mkdir()
    for index, frame in enumerate(result.frames):
        image = matrix_to_image(encode_qr_matrix(frame, 10, "M"), scale=4)
        image.save(frames_dir / f"frame-{index:03d}.png")

    decoded = decode_source(frames_dir)
    assert decoded.data == data
    assert decoded.filename == "notes.json"


def test_single_image(tmp_path: Path) -> None:
    result = packetize(b"single", is_text=True, repair_percent=20)
    image = matrix_to_image(encode_qr_matrix(result.frames[0], 10, "M"), scale=4)
    target = tmp_path / "single.png"
    image.save(target)
    assert read_qr_bytes(image) == result.frames[0]
    assert decode_source(target).data == b"single"


def test_incomplete_transfer(tmp_path: Path) -> None:
    target = tmp_path / "partial.gif"
    build_gif(bytes(range(256)) * 4, target, filename="blob.bin", limit=1)
    with pytest.raises(IncompleteTransferError):
        decode_source(target)


def test_invalid_inputs(tmp_path: Path) -> None:
    with pytest.raises(DecodeError):
        decode_source(tmp_path / "missing.gif")

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    with pytest.raises(DecodeError):
        decode_source(empty_dir)

    text_file = tmp_path / "notes.txt"
    text_file.write_text("not an image")
    with pytest.raises(DecodeError):
        decode_source(text_file)


def test_read_qr_bytes_returns_none_for_blank_image() -> None:
    image_module = pytest.importorskip("PIL.Image")
    assert read_qr_bytes(image_module.new("RGB", (64, 64), "white")) is None


def test_decode_stream_rejects_non_gif() -> None:
    with pytest.raises(DecodeError):
        decode_stream(io.BytesIO(b"not a gif"))
