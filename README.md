# raptorqr

Wire-compatible Python library and terminal CLI for **RaptorQR** animated-QR
file transfer: encode a file or text into a looping stream of QR codes, scan it
with a camera on another device, and reconstruct the original bytes.

`raptorqr` is a Python port of the [`@raptorqr/core`](https://www.npmjs.com/package/@raptorqr/core)
and [`@raptorqr/cli`](https://www.npmjs.com/package/@raptorqr/cli) packages. The
transport format is byte-for-byte compatible with upstream, so Python and Node
senders/receivers can be mixed in either direction.

## Features

- **RaptorQ fountain-code FEC** (RFC 6330) via the `raptorq` PyPI wheel
- **CRC-32C** packet integrity (Castagnoli, via `google-crc32c`)
- **Raw DEFLATE** compression with the upstream threshold/flag heuristics
- **Filename/MIME metadata envelope** for file transfers
- **Byte-mode QR matrices** via `segno` (binary-safe, high bytes preserved)
- **Flicker-free terminal player** with pause, FPS controls and a status bar
- **Animated GIF export** and optional **QR decoding** back to files
- **Playback strategies**: `fast-start`, `balanced`, `even-spread`

## Installation

Run the CLI without installing anything:

```bash
uvx raptorqr --help
```

Install the CLI in an isolated environment:

```bash
pipx install raptorqr
```

Install as a library (or into the current environment):

```bash
pip install raptorqr

# optional extras
pip install 'raptorqr[gif]'      # animated GIF export (Pillow)
pip install 'raptorqr[decode]'   # QR decoding (zxing-cpp + Pillow)
pip install 'raptorqr[dev]'      # tests, lint, typing
```

Python 3.10 or newer is required.

## CLI

Send a file (the filename and MIME type are preserved in the stream):

```bash
raptorqr document.pdf
```

Send text from stdin:

```bash
cat secret.txt | raptorqr
echo "Hello, world!" | raptorqr
```

Tune the QR profile and playback:

```bash
raptorqr --fps 20 --version 20 --ecc L --strategy balanced document.pdf
raptorqr --no-compress --invert --mime text/plain --filename note.txt document.txt
```

Export an animated GIF instead of playing:

```bash
raptorqr --gif stream.gif document.pdf
```

Decode a GIF (or a directory of QR frame images) back into a file:

```bash
raptorqr decode stream.gif -o document.pdf
raptorqr decode frames/ -o document.pdf
raptorqr decode stream.gif --stdout
```

During playback: `q` quits, `Space` pauses/resumes, `+`/`-` change FPS and
`Ctrl-C` quits. The player uses the alternate screen buffer and always restores
the terminal.

### Flags

| Flag | Meaning |
| --- | --- |
| `--fps N` | Playback frame rate (default 10) |
| `--version V` | QR version 1–40 (default 10) |
| `--ecc {L,M,Q,H}` | QR error correction level (default M) |
| `--strategy S` | `fast-start`, `balanced` (default) or `even-spread` |
| `--no-compress` | Disable raw-DEFLATE compression |
| `--invert` | Light-on-dark rendering for light terminal themes |
| `--filename NAME` | Override the filename carried in the stream |
| `--mime TYPE` | Override the MIME type carried in the stream |
| `--gif PATH` | Export an animated GIF instead of playing |
| `-V`, `--app-version` | Print the `raptorqr` version |

## Library API

```python
from raptorqr import Decoder, packetize

# Encode: returns transport frames and playback index metadata.
result = packetize(
    b"hello over QR",
    is_text=True,
    compress=True,
    max_transport_payload_size=201,  # V10-M
    repair_percent=10,
)
for frame in result.frames:
    ...  # render each frame as a QR code

# Decode: stateful; tolerates loss, duplicates and out-of-order frames.
decoder = Decoder()
for frame in result.frames:
    decoded = decoder.push(frame)
    if decoded is not None:
        print(decoded.text)
        break
```

QR matrices and playback order:

```python
from raptorqr import create_playback_orders, encode_qr_matrix, max_byte_capacity

capacity = max_byte_capacity(10, "M")  # 213 bytes for V10-M
matrix = encode_qr_matrix(result.frames[0], 10, "M")  # list[list[bool]]
orders = create_playback_orders(
    result.source_packet_indices,
    result.repair_packet_indices,
    "balanced",
)
print(orders.initial_order, orders.loop_order)
```

Animated GIF export:

```python
from raptorqr.gif import create_qr_gif

matrices = [encode_qr_matrix(frame, 10, "M") for frame in result.frames]
create_qr_gif(matrices, "stream.gif", delay_ms=100, scale=4)
```

QR decoding:

```python
from raptorqr.decode import decode_source

decoded = decode_source("stream.gif")
print(decoded.filename, decoded.mime_type, len(decoded.data))
```

## Protocol compatibility

The transport is profile-agnostic: every frame carries the same 8-byte header
(magic `0x51`, little-endian packed word, 24-bit data length), the FEC payload,
and a little-endian CRC-32C trailer. Receivers infer the QR profile from the
decoded payload length.

| raptorqr (Python) | `@raptorqr/core` | Transport | FEC codec | Notes |
| --- | --- | --- | --- | --- |
| `0.1.x` | `0.1.x` | v1, 8-byte header + CRC-32C | RaptorQ (`symbolIndex = 31`) | Deprecated `js-rlnc` packets are detected but not decoded |

The modern RaptorQ path is the only FEC codec implemented. The deprecated JS
RLNC path and the `--serve` web preview server from upstream are intentionally
out of scope.

## Development

```bash
uv venv
uv pip install -e '.[dev]'
pytest
ruff check .
mypy src
```

Golden interop fixtures live in `tests/fixtures/` and are generated from the
read-only upstream checkout in `_ref/RaptorQR`:

```bash
node scripts/generate_interop_fixtures.mjs
```

## Credits and license

MIT licensed.

Protocol design and the reference implementation: **[infrost/RaptorQR](https://github.com/infrost/RaptorQR)**
(upstream `@raptorqr/core` and `@raptorqr/cli`). This project is an independent
Python port and is not affiliated with the upstream maintainers.

RaptorQ is implemented by [`cberner/raptorq`](https://github.com/cberner/raptorq);
QR encoding uses [`segno`](https://github.com/heuer/segno); CRC-32C uses
[`google-crc32c`](https://github.com/googleapis/python-crc32c).
