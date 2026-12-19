"""``raptorqr`` command line interface.

Encodes a file or stdin into a looping animated QR stream and plays it in the
terminal, or exports the stream as an animated GIF.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__
from .fec import DEFAULT_RAPTORQ_REPAIR_PERCENT, FECError
from .protocol import PacketizeResult, packetize
from .qr import (
    ECC_LEVELS,
    QRError,
    encode_qr_matrix,
    max_byte_capacity,
    module_count,
    normalize_version,
)
from .scheduler import (
    PLAYBACK_STRATEGIES,
    PlaybackOrders,
    PlaybackStrategy,
    create_playback_orders,
    format_playback_strategy,
    normalize_playback_strategy,
)
from .terminal import (
    DEFAULT_FPS,
    MAX_FPS,
    MIN_FPS,
    PlayerState,
    TerminalPlayer,
    TtyKeySource,
    fits_viewport,
    format_status,
    largest_fitting_version,
    render_qr_lines,
    required_viewport,
)

MIME_TYPES = {
    ".txt": "text/plain",
    ".html": "text/html",
    ".css": "text/css",
    ".js": "application/javascript",
    ".ts": "application/typescript",
    ".json": "application/json",
    ".xml": "application/xml",
    ".csv": "text/csv",
    ".md": "text/markdown",
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".zip": "application/zip",
    ".gz": "application/gzip",
    ".tar": "application/x-tar",
    ".mp3": "audio/mpeg",
    ".mp4": "video/mp4",
    ".wasm": "application/wasm",
    ".bin": "application/octet-stream",
}
DEFAULT_MIME_TYPE = "application/octet-stream"
DEFAULT_QR_VERSION = 10
DEFAULT_ECC = "M"

#: QR frame cache size during terminal playback.
FRAME_CACHE_SIZE = 64


class CliError(RuntimeError):
    """User-facing command line error."""


def mime_from_path(path: str) -> str:
    """MIME type from the upstream extension table."""
    suffix = Path(path).suffix.lower()
    return MIME_TYPES.get(suffix, DEFAULT_MIME_TYPE)


def build_parser() -> argparse.ArgumentParser:
    """Create the argument parser."""
    parser = argparse.ArgumentParser(
        prog="raptorqr",
        description=(
            "Encode text or a file into a looping animated QR stream and play it "
            "in the terminal (or export a GIF)."
        ),
        epilog=(
            "Controls during playback: q quit, space pause/resume, +/- adjust FPS, "
            "Ctrl-C quit. Use 'raptorqr decode INPUT' to reconstruct a transfer "
            "from a GIF or a directory of QR images."
        ),
    )
    parser.add_argument(
        "input",
        nargs="?",
        default="-",
        metavar="FILE",
        help="file to send, or '-'/omitted to read stdin",
    )
    parser.add_argument("--fps", type=int, default=DEFAULT_FPS, help="playback frames per second")
    parser.add_argument(
        "--version",
        type=int,
        default=DEFAULT_QR_VERSION,
        metavar="V",
        help=f"QR version 1-40 (default: {DEFAULT_QR_VERSION})",
    )
    parser.add_argument(
        "--ecc",
        type=str.upper,
        choices=list(ECC_LEVELS),
        default=DEFAULT_ECC,
        help=f"QR error correction level (default: {DEFAULT_ECC})",
    )
    parser.add_argument(
        "--strategy",
        choices=list(PLAYBACK_STRATEGIES),
        default="balanced",
        help="packet playback strategy (default: balanced)",
    )
    parser.add_argument(
        "--no-compress",
        action="store_true",
        help="disable raw-DEFLATE compression",
    )
    parser.add_argument(
        "--invert",
        action="store_true",
        help="render light-on-dark for light terminal themes",
    )
    parser.add_argument(
        "--filename",
        default=None,
        help="override the filename carried in the metadata envelope",
    )
    parser.add_argument(
        "--mime",
        default=None,
        help="override the MIME type carried in the metadata envelope",
    )
    parser.add_argument(
        "--gif",
        metavar="PATH",
        default=None,
        help="write an animated GIF to PATH instead of playing",
    )
    parser.add_argument(
        "-V",
        "--app-version",
        action="version",
        version=f"%(prog)s {__version__}",
        help="show the raptorqr version and exit",
    )
    return parser


def read_input(
    path: str,
    filename_override: str | None,
    mime_override: str | None,
) -> tuple[bytes, bool, str | None, str | None]:
    """Read file or stdin bytes and resolve text/file semantics."""
    if path == "-":
        data = sys.stdin.buffer.read()
        is_text = filename_override is None
        filename = filename_override
        mime = mime_override or (DEFAULT_MIME_TYPE if filename else None)
    else:
        source = Path(path)
        if not source.exists():
            raise CliError(f"file not found: {path}")
        if not source.is_file():
            raise CliError(f"not a regular file: {path}")
        data = source.read_bytes()
        is_text = False
        filename = filename_override or source.name
        mime = mime_override or mime_from_path(source.name)
    return data, is_text, filename, mime


def transport_mtu(version: int, ecc: str) -> int:
    """Maximum RaptorQ transport payload for a QR profile."""
    return max_byte_capacity(version, ecc) - 12


def _resolve_version(version: int, gif: str | None) -> int:
    if gif is not None:
        return version
    if not sys.stdout.isatty():
        raise CliError(
            "refusing to play a QR stream to a non-TTY output; "
            "use --gif PATH to export, or run in a terminal"
        )
    columns, lines = shutil.get_terminal_size()
    if fits_viewport(version, columns, lines):
        return version
    fitting = largest_fitting_version(version, columns, lines)
    if fitting is None:
        need_columns, need_lines = required_viewport(1)
        raise CliError(
            f"terminal is too small ({columns}x{lines}); a V1 QR needs {need_columns}x{need_lines}"
        )
    print(
        f"raptorqr: V{version} QR does not fit the terminal ({columns}x{lines}); using V{fitting}",
        file=sys.stderr,
    )
    return fitting


def _frame_positions(orders: PlaybackOrders) -> tuple[int, int]:
    """Return (frame_count, loop_start) for initial-then-loop playback."""
    return len(orders.initial_order) + len(orders.loop_order), len(orders.initial_order)


def _packet_index(orders: PlaybackOrders, position: int) -> int:
    if position < len(orders.initial_order):
        return orders.initial_order[position]
    loop = orders.loop_order
    return loop[(position - len(orders.initial_order)) % len(loop)]


def export_gif(
    target: str,
    result: PacketizeResult,
    orders: PlaybackOrders,
    *,
    version: int,
    ecc: str,
    fps: int,
) -> int:
    """Write the looping playback order as an animated GIF."""
    try:
        from .gif import create_qr_gif
    except ImportError as exc:
        raise CliError(str(exc)) from exc

    order = orders.loop_order
    matrices = [encode_qr_matrix(result.frames[index], version, ecc) for index in order]
    scale = max(2, round(360 / (module_count(version) + 8)))
    create_qr_gif(
        matrices,
        target,
        delay_ms=max(1, round(1000 / fps)),
        scale=scale,
    )
    print(f"wrote {target} ({len(matrices)} frames)")
    return 0


def play(
    result: PacketizeResult,
    orders: PlaybackOrders,
    *,
    version: int,
    ecc: str,
    fps: int,
    invert: bool,
    filename: str,
    strategy: PlaybackStrategy,
) -> int:
    """Run the terminal player."""
    frame_count, loop_start = _frame_positions(orders)
    cache: dict[int, list[str]] = {}

    def frame_lines(position: int) -> Sequence[str]:
        packet_index = _packet_index(orders, position)
        cached = cache.get(packet_index)
        if cached is None:
            matrix = encode_qr_matrix(result.frames[packet_index], version, ecc)
            cached = render_qr_lines(matrix, invert=invert)
            if len(cache) >= FRAME_CACHE_SIZE:
                cache.pop(next(iter(cache)))
            cache[packet_index] = cached
        return cached

    columns, _ = shutil.get_terminal_size()

    def status(state: PlayerState) -> str:
        return format_status(
            state,
            filename=filename,
            size=result.data_length,
            compressed=result.is_compressed,
            strategy=format_playback_strategy(strategy),
            width=columns,
        )

    player = TerminalPlayer(
        frame_lines,
        frame_count,
        status,
        fps=fps,
        keys=TtyKeySource(),
        loop_start=loop_start,
    )
    player.run()
    return 0


def _run(args: argparse.Namespace) -> int:
    if not MIN_FPS <= args.fps <= MAX_FPS:
        raise CliError(f"--fps must be between {MIN_FPS} and {MAX_FPS}, got {args.fps}")

    try:
        requested_version = normalize_version(args.version)
    except QRError as exc:
        raise CliError(str(exc)) from exc
    version = _resolve_version(requested_version, args.gif)
    data, is_text, filename, mime = read_input(args.input, args.filename, args.mime)
    if not data:
        raise CliError("no input data. Provide a file path or pipe data to stdin.")

    try:
        mtu = transport_mtu(version, args.ecc)
        if mtu <= 4:
            raise CliError(
                f"V{version}-{args.ecc} is too small to carry a RaptorQ payload "
                f"(MTU {mtu}); choose a larger version or lower ECC"
            )

        result = packetize(
            data,
            is_text=is_text,
            compress=not args.no_compress,
            filename=filename,
            mime_type=mime,
            max_transport_payload_size=mtu,
            repair_percent=DEFAULT_RAPTORQ_REPAIR_PERCENT,
        )
        orders = create_playback_orders(
            result.source_packet_indices,
            result.repair_packet_indices,
            normalize_playback_strategy(args.strategy),
        )
        if args.gif is not None:
            return export_gif(
                args.gif,
                result,
                orders,
                version=version,
                ecc=args.ecc,
                fps=args.fps,
            )
        return play(
            result,
            orders,
            version=version,
            ecc=args.ecc,
            fps=args.fps,
            invert=args.invert,
            filename=filename or "stdin",
            strategy=normalize_playback_strategy(args.strategy),
        )
    except (FECError, QRError, ValueError) as exc:
        raise CliError(str(exc)) from exc


def build_decode_parser() -> argparse.ArgumentParser:
    """Create the ``raptorqr decode`` argument parser."""
    parser = argparse.ArgumentParser(
        prog="raptorqr decode",
        description=(
            "Reconstruct a transfer from an animated GIF, a single QR image, "
            "or a directory of QR frame images."
        ),
    )
    parser.add_argument("input", metavar="INPUT", help="GIF, image or directory of frames")
    parser.add_argument(
        "-o",
        "--output",
        default=None,
        help="write the decoded file here (default: transmitted filename or recovered.bin)",
    )
    parser.add_argument(
        "--stdout",
        action="store_true",
        help="write the decoded bytes to stdout instead of a file",
    )
    return parser


def _safe_output_name(filename: str | None) -> str:
    if not filename:
        return "recovered.bin"
    name = Path(filename.replace("\\", "/")).name
    return name or "recovered.bin"


def _decode_main(argv: Sequence[str]) -> int:
    parser = build_decode_parser()
    args = parser.parse_args(argv)
    try:
        from .decode import DecodeError, decode_source
    except ImportError as exc:
        print(f"raptorqr: {exc}", file=sys.stderr)
        return 1

    try:
        decoded = decode_source(args.input)
    except DecodeError as exc:
        print(f"raptorqr: {exc}", file=sys.stderr)
        return 1

    if args.stdout or (args.output is None and decoded.is_text):
        if decoded.text is not None:
            sys.stdout.write(decoded.text)
        else:
            sys.stdout.buffer.write(decoded.data)
        return 0

    output = Path(args.output) if args.output else Path(_safe_output_name(decoded.filename))
    output.write_bytes(decoded.data)
    print(f"wrote {output}", file=sys.stderr)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] == "decode":
        return _decode_main(arguments[1:])

    parser = build_parser()
    args = parser.parse_args(arguments)
    try:
        return _run(args)
    except CliError as exc:
        print(f"raptorqr: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
