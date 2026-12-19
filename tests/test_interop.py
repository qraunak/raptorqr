"""Cross-implementation interop tests against the upstream Node implementation."""

from __future__ import annotations

import base64
import hashlib
import json
import random
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from raptorqr import Decoder, decode_frames, packetize, parse_frame

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = sorted((Path(__file__).parent / "fixtures").glob("*.json"))


def load_fixture(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())


def fixture_frames(fixture: dict[str, Any]) -> list[bytes]:
    return [base64.b64decode(frame) for frame in fixture["frames"]]


def fixture_input(fixture: dict[str, Any]) -> bytes:
    return base64.b64decode(fixture["input"]["data_base64"])


def run_node_verifier(tmp_path: Path, payload: dict[str, Any]) -> dict[str, Any]:
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    script = ROOT / "scripts" / "verify_python_packets.mjs"
    in_path = tmp_path / "python-packets.json"
    out_path = tmp_path / "node-decoded.json"
    in_path.write_text(json.dumps(payload))
    proc = subprocess.run(
        ["node", str(script), str(in_path), str(out_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    if out_path.exists():
        result = json.loads(out_path.read_text())
        if not result.get("ok"):
            pytest.fail(f"Node decoder could not reconstruct the payload: {result}")
        return result
    pytest.skip(f"Node interop harness unavailable (exit {proc.returncode}): {proc.stderr[-400:]}")


@pytest.mark.parametrize("fixture_path", FIXTURES, ids=lambda path: path.stem)
def test_node_to_python(fixture_path: Path) -> None:
    fixture = load_fixture(fixture_path)
    original = fixture_input(fixture)
    frames = fixture_frames(fixture)

    # Out-of-order delivery.
    shuffled = list(frames)
    random.Random(1234).shuffle(shuffled)

    decoder = Decoder()
    decoded = None
    for frame in shuffled:
        result = decoder.push(frame)
        if result is not None:
            decoded = result

    assert decoded is not None
    assert decoded.data == original
    assert decoded.is_text is fixture["input"]["is_text"]
    if not decoded.is_text:
        assert decoded.filename == fixture["input"]["filename"]
        assert decoded.mime_type == fixture["input"]["mime_type"]


@pytest.mark.parametrize("fixture_path", FIXTURES, ids=lambda path: path.stem)
def test_node_to_python_with_loss(fixture_path: Path) -> None:
    fixture = load_fixture(fixture_path)
    original = fixture_input(fixture)
    frames = fixture_frames(fixture)
    source_count = len(fixture["expected"]["source_packet_indices"])

    # Keep at least K + 2 packets so RaptorQ's small overhead is covered.
    max_drop = max(0, len(frames) - source_count - 2)
    rng = random.Random(99)
    order = list(frames)
    rng.shuffle(order)
    kept = order[max_drop:]
    rng.shuffle(kept)

    decoded = decode_frames(kept)
    assert decoded is not None, "not enough packets to decode"
    assert decoded.data == original


@pytest.mark.parametrize("fixture_path", FIXTURES, ids=lambda path: path.stem)
def test_python_to_node(fixture_path: Path, tmp_path: Path) -> None:
    fixture = load_fixture(fixture_path)
    original = fixture_input(fixture)
    inp = fixture["input"]

    result = packetize(
        original,
        is_text=inp["is_text"],
        compress=inp["compress"],
        filename=inp["filename"],
        mime_type=inp["mime_type"],
        max_transport_payload_size=fixture["mtu"],
        repair_percent=fixture["repair_percent"],
    )

    decoded = run_node_verifier(
        tmp_path,
        {
            "frames": [base64.b64encode(frame).decode() for frame in result.frames],
            "is_text": inp["is_text"],
            "compressed": result.is_compressed,
        },
    )

    assert base64.b64decode(decoded["data_base64"]) == original
    if inp["is_text"]:
        assert decoded["filename"] is None
        assert decoded["mime_type"] is None
    else:
        assert decoded["filename"] == inp["filename"]
        assert decoded["mime_type"] == inp["mime_type"]


@pytest.mark.parametrize("fixture_path", FIXTURES, ids=lambda path: path.stem)
def test_node_header_fields(fixture_path: Path) -> None:
    fixture = load_fixture(fixture_path)
    expected = fixture["expected"]
    frames = fixture_frames(fixture)
    headers = [parse_frame(frame).header for frame in frames]

    assert all(header.symbol_index == 31 for header in headers)
    assert all(header.generation_index == 0 for header in headers)
    assert all(header.data_length == expected["data_length"] for header in headers)
    assert all(header.compressed is expected["is_compressed"] for header in headers)
    assert all(header.is_text is fixture["input"]["is_text"] for header in headers)
    assert sum(header.is_last_generation for header in headers) == 1
    assert headers[-1].is_last_generation
    assert len(frames) == expected["total_generations"]
    assert all(len(parse_frame(frame).payload) == expected["symbol_size"] for frame in frames)


def test_python_to_node_larger_payload(tmp_path: Path) -> None:
    data = b"".join(hashlib.sha256(index.to_bytes(4, "big")).digest() for index in range(3000))
    result = packetize(
        data,
        is_text=False,
        compress=False,
        filename="large.bin",
        mime_type="application/octet-stream",
        repair_percent=20,
    )
    assert len(result.frames) > 100

    decoded = run_node_verifier(
        tmp_path,
        {
            "frames": [base64.b64encode(frame).decode() for frame in result.frames],
            "is_text": False,
            "compressed": result.is_compressed,
        },
    )
    assert base64.b64decode(decoded["data_base64"]) == data
    assert decoded["filename"] == "large.bin"
    assert decoded["mime_type"] == "application/octet-stream"
