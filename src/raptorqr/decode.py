"""QR frame decoding: reconstruct a transfer from images or an animated GIF.

Optional dependency: install ``raptorqr[decode]`` (zxing-cpp + Pillow).

Supported inputs:
* an animated GIF (every frame is scanned);
* a directory of image files (sorted naturally by filename);
* a single image file.

Each QR payload is a complete RaptorQR transport frame, which is fed to the
stateful :class:`raptorqr.protocol.Decoder`; duplicates, losses and out-of-order
frames are handled by the protocol layer.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import BinaryIO

try:
    import zxingcpp
    from PIL import Image, ImageSequence
except ImportError as exc:  # pragma: no cover - exercised only without extras
    raise ImportError(
        "QR decoding requires zxing-cpp and Pillow. "
        "Install them with: pip install 'raptorqr[decode]'"
    ) from exc

from .preprocess import DecodedPayload
from .protocol import Decoder

IMAGE_SUFFIXES = frozenset(
    {".png", ".gif", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".ppm"}
)
QR_FORMAT = zxingcpp.BarcodeFormats(zxingcpp.BarcodeFormat.QRCode)


class DecodeError(RuntimeError):
    """Raised when no source images are found or a transfer is incomplete."""


class IncompleteTransferError(DecodeError):
    """Raised when the scanned frames do not contain a complete transfer."""


def _natural_key(path: Path) -> list[str | int]:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", path.name)]


def iter_gif_frames(path: str | Path) -> Iterator[Image.Image]:
    """Yield every frame of an animated GIF as an RGB image."""
    with Image.open(path) as image:
        for frame in ImageSequence.Iterator(image):
            yield frame.convert("RGB")


def iter_directory_frames(directory: str | Path) -> Iterator[Image.Image]:
    """Yield images from a directory, sorted naturally by filename."""
    paths = sorted(
        (path for path in Path(directory).iterdir() if path.suffix.lower() in IMAGE_SUFFIXES),
        key=_natural_key,
    )
    if not paths:
        raise DecodeError(f"no supported image files in {directory}")
    for path in paths:
        if path.suffix.lower() == ".gif":
            yield from iter_gif_frames(path)
        else:
            with Image.open(path) as image:
                yield image.convert("RGB")


def iter_source_frames(source: str | Path) -> Iterator[Image.Image]:
    """Yield frames from a GIF, an image file or a directory of images."""
    path = Path(source)
    if not path.exists():
        raise DecodeError(f"input not found: {source}")
    if path.is_dir():
        yield from iter_directory_frames(path)
    elif path.suffix.lower() == ".gif":
        yield from iter_gif_frames(path)
    elif path.suffix.lower() in IMAGE_SUFFIXES:
        with Image.open(path) as image:
            yield image.convert("RGB")
    else:
        raise DecodeError(f"unsupported input {source!r}; expected a GIF, an image or a directory")


def read_qr_bytes(image: Image.Image) -> bytes | None:
    """Return the raw QR payload of an image, or ``None`` when no QR is found."""
    result = zxingcpp.read_barcode(image, formats=QR_FORMAT)
    if result is None:
        return None
    return bytes(result.bytes)


def decode_source(
    source: str | Path,
    *,
    on_progress: Callable[[int, int], None] | None = None,
) -> DecodedPayload:
    """Scan a GIF/image/directory and reconstruct the transfer.

    ``on_progress`` receives ``(unique_packets, data_length)`` after each
    accepted QR frame.
    """
    decoder = Decoder()
    try:
        for image in iter_source_frames(source):
            payload = read_qr_bytes(image)
            if payload is None:
                continue
            decoded = decoder.push(payload)
            if on_progress is not None:
                on_progress(decoder.unique_packets, decoder.data_length or 0)
            if decoded is not None:
                return decoded
    except OSError as exc:
        raise DecodeError(f"cannot read image data from {source}: {exc}") from exc

    raise IncompleteTransferError(
        f"incomplete transfer: {decoder.unique_packets} unique packets, "
        f"expected data length {decoder.data_length or 'unknown'}"
    )


def decode_stream(
    stream: BinaryIO,
    *,
    on_progress: Callable[[int, int], None] | None = None,
) -> DecodedPayload:
    """Decode an animated GIF from a binary file object."""
    decoder = Decoder()
    try:
        with Image.open(stream) as image:
            for frame in ImageSequence.Iterator(image):
                payload = read_qr_bytes(frame.convert("RGB"))
                if payload is None:
                    continue
                decoded = decoder.push(payload)
                if on_progress is not None:
                    on_progress(decoder.unique_packets, decoder.data_length or 0)
                if decoded is not None:
                    return decoded
    except OSError as exc:
        raise DecodeError(f"cannot read GIF data: {exc}") from exc

    raise IncompleteTransferError(
        f"incomplete transfer: {decoder.unique_packets} unique packets, "
        f"expected data length {decoder.data_length or 'unknown'}"
    )
