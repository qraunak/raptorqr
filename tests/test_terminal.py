"""Tests for terminal rendering and the playback loop."""

from __future__ import annotations

import io
import re

import pytest

from raptorqr.terminal import (
    CURSOR_HOME,
    DARK_STYLE,
    ENTER_ALT_SCREEN,
    EXIT_ALT_SCREEN,
    LIGHT_STYLE,
    IteratorKeySource,
    PlayerState,
    TerminalPlayer,
    format_bytes,
    format_status,
    largest_fitting_version,
    render_qr_lines,
    required_viewport,
    truncate_line,
)

ANSI_COLOUR = re.compile(r"\x1b\[[0-9;]*m")


def strip_colour(line: str) -> str:
    return ANSI_COLOUR.sub("", line)


def test_render_2x2_default_quiet_zone() -> None:
    lines = [strip_colour(line) for line in render_qr_lines([[True, True], [True, True]])]
    assert len(lines) == 5
    assert lines[0] == " " * 10
    assert lines[1] == " " * 10
    assert lines[2] == "    \u2588\u2588    "
    assert lines[3] == " " * 10
    assert lines[4] == " " * 10


def test_render_mixed_4x4() -> None:
    matrix = [
        [True, False, True, False],
        [False, True, False, True],
        [True, True, False, False],
        [False, False, True, True],
    ]
    lines = [strip_colour(line) for line in render_qr_lines(matrix)]
    assert len(lines) == 6
    assert lines[2][4:8] == "\u2580\u2584\u2580\u2584"
    assert lines[3][4:8] == "\u2580\u2580\u2584\u2584"


def test_render_odd_row_count() -> None:
    matrix = [[True, False, True], [False, True, False], [True, False, True]]
    lines = [strip_colour(line) for line in render_qr_lines(matrix)]
    assert len(lines) == 6
    assert len(lines[3]) == 11
    assert lines[3][4] == "\u2580"
    assert lines[3][5] == " "
    assert lines[3][6] == "\u2580"


def test_render_custom_and_zero_quiet_zone() -> None:
    matrix = [[True, True], [True, True]]
    assert len(render_qr_lines(matrix, quiet_zone=2)) == 3
    lines = [strip_colour(line) for line in render_qr_lines(matrix, quiet_zone=0)]
    assert lines == ["\u2588\u2588"]


def test_render_ansi_wrapping_and_invert() -> None:
    matrix = [[True, False], [False, True]]
    normal = render_qr_lines(matrix)
    inverted = render_qr_lines(matrix, invert=True)
    for line in normal:
        assert line.startswith(LIGHT_STYLE)
        assert line.endswith("\x1b[0m")
    for line in inverted:
        assert line.startswith(DARK_STYLE)
        assert line.endswith("\x1b[0m")


def test_render_validation() -> None:
    with pytest.raises(ValueError):
        render_qr_lines([])
    with pytest.raises(ValueError):
        render_qr_lines([[True, False], [True]])
    with pytest.raises(ValueError):
        render_qr_lines([[True]], quiet_zone=-1)


def test_required_viewport_v10() -> None:
    # 57 modules + 8 quiet columns; 29 half-block rows + 4 quiet + status.
    assert required_viewport(10) == (65, 34)
    assert required_viewport(10, status_bar=False) == (65, 33)


def test_largest_fitting_version() -> None:
    assert largest_fitting_version(20, 65, 34) == 10
    assert largest_fitting_version(20, 10_000, 10_000) == 20
    assert largest_fitting_version(20, 10, 10) is None


def test_format_bytes() -> None:
    assert format_bytes(512) == "512 B"
    assert format_bytes(2048) == "2.0 KB"
    assert format_bytes(5 * 1024 * 1024) == "5.0 MB"


def test_truncate_line() -> None:
    assert truncate_line("hello", 10) == "hello"
    assert truncate_line("hello world", 6) == "hello\u2026"
    assert truncate_line("hello", 0) == ""


def test_format_status() -> None:
    state = PlayerState(frame_index=2, frame_count=10, fps=12, paused=False)
    line = format_status(
        state,
        filename="notes.json",
        size=2048,
        compressed=True,
        strategy="Balanced",
    )
    expected = (
        "notes.json \u00b7 2.0 KB \u00b7 compressed \u00b7 12 FPS \u00b7 frame 3/10 \u00b7 Balanced"
    )
    assert line == expected

    paused = format_status(
        PlayerState(0, 1, 10, True),
        filename="stdin",
        size=10,
        compressed=False,
        strategy="Fast start",
    )
    assert paused.startswith("PAUSED \u00b7 ")


def test_player_controls_and_cleanup() -> None:
    output = io.StringIO()
    keys = IteratorKeySource(["+", " ", " ", "-", "q"])
    player = TerminalPlayer(
        frame_lines=lambda index: [f"frame-{index}"],
        frame_count=3,
        status=lambda state: f"fps={state.fps} paused={state.paused} frame={state.frame_index}",
        fps=10,
        output=output,
        keys=keys,
    )
    player.run()

    text = output.getvalue()
    assert text.startswith(ENTER_ALT_SCREEN)
    assert text.endswith(EXIT_ALT_SCREEN)
    assert CURSOR_HOME in text
    assert "fps=11" in text
    assert "paused=True" in text
    assert "fps=10" in text


def test_player_loop_start_validation() -> None:
    with pytest.raises(ValueError):
        TerminalPlayer(
            frame_lines=lambda index: ["x"],
            frame_count=2,
            status=lambda state: "",
            loop_start=2,
        )
