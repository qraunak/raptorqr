"""End-to-end tests for the ``raptorqr`` command line interface."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from raptorqr.cli import _frame_positions, _packet_index
from raptorqr.scheduler import create_playback_orders

ROOT = Path(__file__).resolve().parents[1]


def run_cli(
    args: list[str], input_bytes: bytes | None = None
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-m", "raptorqr.cli", *args],
        cwd=ROOT,
        input=input_bytes,
        capture_output=True,
        timeout=180,
        check=False,
    )


def open_gif(path: Path):  # type: ignore[no-untyped-def]
    image_module = pytest.importorskip("PIL.Image")
    return image_module.open(path)


def test_help() -> None:
    proc = run_cli(["--help"])
    assert proc.returncode == 0
    assert b"usage: raptorqr" in proc.stdout
    assert b"--strategy" in proc.stdout


def test_app_version() -> None:
    proc = run_cli(["--app-version"])
    assert proc.returncode == 0
    assert b"raptorqr" in proc.stdout


def test_gif_from_stdin(tmp_path: Path) -> None:
    target = tmp_path / "stdin.gif"
    proc = run_cli(["--gif", str(target)], b"hello from stdin")
    assert proc.returncode == 0, proc.stderr
    assert target.read_bytes()[:6] in (b"GIF87a", b"GIF89a")
    with open_gif(target) as image:
        assert image.n_frames >= 1


def test_gif_from_file_with_options(tmp_path: Path) -> None:
    source = tmp_path / "notes.json"
    source.write_bytes(b'{"hello": "world", "numbers": [1, 2, 3]}' * 20)
    target = tmp_path / "out.gif"
    proc = run_cli(
        [
            str(source),
            "--gif",
            str(target),
            "--fps",
            "30",
            "--strategy",
            "even-spread",
            "--invert",
            "--filename",
            "renamed.json",
            "--mime",
            "application/json",
        ]
    )
    assert proc.returncode == 0, proc.stderr
    assert b"wrote" in proc.stdout
    with open_gif(target) as image:
        assert image.n_frames >= 1


def test_invalid_ecc_is_usage_error(tmp_path: Path) -> None:
    proc = run_cli(["--ecc", "X", "--gif", str(tmp_path / "x.gif")], b"data")
    assert proc.returncode == 2
    assert b"--ecc" in proc.stderr


def test_invalid_fps(tmp_path: Path) -> None:
    proc = run_cli(["--fps", "0", "--gif", str(tmp_path / "x.gif")], b"data")
    assert proc.returncode == 1
    assert b"--fps" in proc.stderr


def test_invalid_qr_version(tmp_path: Path) -> None:
    proc = run_cli(["--version", "99", "--gif", str(tmp_path / "x.gif")], b"data")
    assert proc.returncode == 1
    assert b"QR version" in proc.stderr


def test_missing_file(tmp_path: Path) -> None:
    proc = run_cli([str(tmp_path / "nope.bin"), "--gif", str(tmp_path / "x.gif")])
    assert proc.returncode == 1
    assert b"file not found" in proc.stderr


def test_empty_stdin(tmp_path: Path) -> None:
    proc = run_cli(["--gif", str(tmp_path / "x.gif")], b"")
    assert proc.returncode == 1
    assert b"no input data" in proc.stderr


def test_non_tty_guardrail() -> None:
    proc = run_cli([], b"play me")
    assert proc.returncode == 1
    assert b"non-TTY" in proc.stderr


def test_packet_order_helpers() -> None:
    orders = create_playback_orders([0, 2, 4], [1, 3], "balanced")
    frame_count, loop_start = _frame_positions(orders)
    assert frame_count == 10
    assert loop_start == 5
    assert [_packet_index(orders, index) for index in range(7)] == [0, 2, 4, 1, 3, 0, 2]


def test_decode_cli_gif_to_file(tmp_path: Path) -> None:
    pytest.importorskip("zxingcpp")
    pytest.importorskip("PIL.Image")
    source = tmp_path / "payload.bin"
    source.write_bytes(bytes(range(256)) * 4)
    gif = tmp_path / "stream.gif"
    assert run_cli([str(source), "--gif", str(gif)]).returncode == 0

    output = tmp_path / "decoded.bin"
    proc = run_cli(["decode", str(gif), "-o", str(output)])
    assert proc.returncode == 0, proc.stderr
    assert output.read_bytes() == source.read_bytes()


def test_decode_cli_text_to_stdout(tmp_path: Path) -> None:
    pytest.importorskip("zxingcpp")
    pytest.importorskip("PIL.Image")
    gif = tmp_path / "text.gif"
    assert run_cli(["--gif", str(gif)], b"hello decode cli").returncode == 0

    proc = run_cli(["decode", str(gif)])
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == b"hello decode cli"


def test_decode_cli_bad_input(tmp_path: Path) -> None:
    proc = run_cli(["decode", str(tmp_path / "missing.gif")])
    assert proc.returncode == 1
    assert b"not found" in proc.stderr


@pytest.mark.skipif(os.name != "posix", reason="pty playback test is POSIX-only")
def test_pty_playback_and_controls(tmp_path: Path) -> None:
    import pty

    payload = tmp_path / "payload.bin"
    payload.write_bytes(bytes(range(256)) * 8)

    pid, fd = pty.fork()
    if pid == 0:  # pragma: no cover - child process
        os.execvpe(
            sys.executable,
            [
                sys.executable,
                "-m",
                "raptorqr.cli",
                str(payload),
                "--fps",
                "30",
                "--version",
                "5",
            ],
            os.environ,
        )
        os._exit(127)

    try:
        time.sleep(1.5)
        # Pause, bump FPS, then quit. The tty buffers these until read.
        os.write(fd, b" +q")

        output = bytearray()
        while True:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            output += chunk
        _, status = os.waitpid(pid, 0)
    finally:
        os.close(fd)

    assert os.waitstatus_to_exitcode(status) == 0
    assert b"\x1b[?1049h" in output
    assert b"\x1b[?1049l" in output
    assert b"PAUSED" in output
    assert b"31 FPS" in output
    assert b"\xe2\x96" in output  # half-block characters
