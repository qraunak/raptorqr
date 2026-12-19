# RaptorQR wire specification (verified from `_ref/RaptorQR`)

Provenance: `_ref/RaptorQR` @ commit `fdb434e1fc1126f84b98e407be8d24bbb683b597`
(2026-07-13), packages `@raptorqr/core` / `@raptorqr/cli` version `0.1.1`.
Every fact below was read from the reference sources listed in §10. Nothing here
is guessed; where the task brief differs from the reference, the reference wins.

Scope of the Python port: the modern RaptorQ path (`wasm-raptorq`) only.
Deprecated `js-rlnc` / `legacy_rlnc` code and the `--serve` web server are out of
scope, but their wire behavior is noted where it affects detection.

---

## 1. Transport frame

A frame is one QR symbol's byte string:

```
+--------+------------------+----------------+-------------------+--------------+
| offset | size             | field          | encoding          | notes        |
+--------+------------------+----------------+-------------------+--------------+
| 0      | 1                | magic          | 0x51 ('Q')        | required     |
| 1      | 4                | packed_word    | uint32 little-end | see §2        |
| 5      | 3                | data_length    | uint24 little-end | 0..16,777,215|
| 8      | N                | payload        | raw bytes         | FEC packet   |
| 8+N    | 4                | crc32c         | uint32 little-end | see §3        |
+--------+------------------+----------------+-------------------+--------------+
```

- Fixed header size `HEADER_SIZE = 8`; CRC trailer `CRC32C_SIZE = 4`;
  `PACKET_OVERHEAD = 12`.
- `data_length` is the length of the **preprocessed object** (§4), repeated in
  every frame. It is *not* the payload length. `parsePacket` derives the payload
  length from the actual frame size: `payload_len = len(frame) - 8 - 4`.
- `data_length` is 24-bit: the preprocessed object must be at most 16,777,215
  bytes. (Upstream truncates silently; the Python port raises an error.)
- Minimum valid frame: 12 bytes (`parsePacket`); `parseHeader` needs 8.
- Parsing rejects any magic byte other than `0x51` and any CRC mismatch.
- Default CLI profile V10-M gives `MAX_PACKET_SIZE = 213` and
  `MAX_PAYLOAD_SIZE = 201` (213 − 8 − 4).

## 2. Packed header word

`packed_word` is a uint32 little-endian at offset 1.

| bits  | width | field             | meaning                                   |
|-------|-------|-------------------|-------------------------------------------|
| 0–11  | 12    | generationIndex   | 0..4095                                   |
| 12–23 | 12    | totalGenerations  | 0..4095                                   |
| 24–28 | 5     | symbolIndex       | 0..31                                     |
| 29    | 1     | isText            | 1 = text, 0 = file                        |
| 30    | 1     | isLastGeneration  | 1 = last frame/transfer packet             |
| 31    | 1     | compressed        | 1 = payload is deflate-raw compressed      |

Serialization: `word = gen | (totalGens << 12) | (symbolIndex << 24) |
(isText << 29) | (isLast << 30) | (compressed << 31)`, all masked with
`& 0xfff`, `& 0x1f`, etc., then `>>> 0`.

### Symbol index conventions

| symbolIndex | codec                         | meaning                          |
|-------------|-------------------------------|----------------------------------|
| 0–15        | `js-rlnc` (deprecated)         | systematic source symbol         |
| 16–23       | `js-rlnc` (deprecated)         | coded repair symbol              |
| 31          | `wasm-raptorq` (modern path)   | RaptorQ transport packet sentinel|
| other       | reserved                      | reject/ignore                    |

`packetCodec(header)` is `'wasm-raptorq'` iff `symbolIndex === 31`, else
`'js-rlnc'`.

## 3. CRC-32C

- Castagnoli polynomial `0x1EDC6F41`, reflected form `0x82F63B78`, standard
  CRC: init `0xFFFFFFFF`, reflected byte loop, final XOR `0xFFFFFFFF`.
- Coverage: **header bytes (8) followed by payload bytes (N)**. The CRC field
  itself is not covered.
- Stored as uint32 **little-endian** in the 4-byte trailer.
- Implement with `google-crc32c` (same numeric value as the JS table
  implementation); do **not** use `zlib.crc32` (IEEE polynomial).
- Python: `struct.pack("<I", google_crc32c.value(header + payload))`; verify by
  comparing the computed uint32 to `struct.unpack("<I", trailer)[0]`.

## 4. Preprocessing (payload before FEC)

Reference: `sender/preprocess_payload.ts`, `preprocess/compress.ts`,
`apps/web/src/workers/decode.worker.ts` (`completeDecodedPayload`).

### 4.1 Metadata envelope

Wrapping happens **only** when `isText == false` **and** a filename is given:

```
u8  nameLen        (min(len(utf8(filename)), 255))
    name bytes     (UTF-8, truncated to 255)
u8  mimeLen        (min(len(utf8(mime || "application/octet-stream")), 255))
    mime bytes     (UTF-8, truncated to 255)
    raw data
```

If `isText` is true, or no filename is supplied, the data is not wrapped (a
supplied MIME alone never triggers wrapping). Text is never wrapped.

### 4.2 Compression

- Applied after wrapping, over the **wrapped bytes** (metadata included).
- Only if `compress == true` **and** `wrapped.length > 64`.
- Raw DEFLATE (RFC 1951): fflate `deflateSync` / `CompressionStream('deflate-raw')`;
  Python `zlib.compressobj(wbits=-15)` / `zlib.decompressobj(-15)`.
- The compressed form is used only if `len(compressed) < len(wrapped)`
  (strictly smaller). Otherwise the wrapped bytes are sent uncompressed.
- The `compressed` header flag reflects the actual choice. There is no
  uncompressed-length field on the wire.
- `shouldCompress()` (3 % heuristic) exists in `compress.ts` but is **not** used
  by the packetizer; do not apply it.

### 4.3 Decode order

1. Collect FEC packets, reassemble `preprocessed` bytes of `dataLength`.
2. If `compressed`: raw-inflate first.
3. If `!isText`: attempt envelope parse on the inflated bytes:
   - require `len >= 2`; `nameLen = b[0]`;
   - require `len >= 2 + nameLen`; `mimeLen = b[1 + nameLen]`;
   - `metaEnd = 2 + nameLen + mimeLen`; require `len >= metaEnd`;
   - filename = UTF-8 `b[1:1+nameLen]`, mime = UTF-8 `b[2+nameLen:metaEnd]`,
     data = `b[metaEnd:]`.
   - Otherwise leave the bytes untouched. This parse is attempted even when the
     sender did not wrap, so mirror it exactly for compatibility.
4. Text mode: UTF-8 decode of the final bytes.

## 5. RaptorQ FEC

Reference: `raptorqr-raptorq-wasm/src/build_raptorq_wasm_colab.py` (Rust wrapper
source), `sender/raptorq_packetizer.ts`, `fec/raptorq_wasm.ts`,
`apps/web/src/workers/decode.worker.ts`. Crate: `raptorq = 2.0.1`.

### 5.1 Object transmission information (OTI)

Given `max_transport_payload_size` = MTU = the transport payload length
(e.g. 201 for V10-M):

```
symbol_size      = MTU - 4            (4-byte RaptorQ Payload ID)
transfer_length  = len(preprocessed)  (dataLength)
total_symbols    = max(1, ceil(transfer_length / symbol_size))
source_blocks    = max(1, ceil(total_symbols / 56_403))
OTI              = ObjectTransmissionInformation::new(
                       transfer_length, symbol_size, source_blocks, 1, 1)
```

`sub_blocks = 1`, `symbol_alignment = 1`. More than 255 source blocks is an
error. The decoder reconstructs the same OTI from `dataLength` (header) and
`payload.length` (MTU); the profile/MTU is not carried explicitly.

### 5.2 Encoder

```
encoder = Encoder::new(data, OTI)          // NOT with_defaults in the reference
for block in encoder.get_block_encoders():
    emit block.source_packets()
    emit block.repair_packets(0, ceil(source_packet_count * repair_percent / 100))
```

- Default `repair_percent = 10` (0..100 allowed; `DEFAULT_RAPTORQ_REPAIR_PERCENT`).
- Repair count uses integer ceil: `(source * pct + 99) / 100`.
- Canonical packet order is block-by-block: all source packets of block 0, its
  repair packets, then block 1, etc.
- `EncodingPacket::serialize()` output = 4-byte Payload ID + symbol bytes:
  - byte 0: source block number (u8);
  - bytes 1–3: encoding symbol ID, **24-bit big-endian**;
  - bytes 4..: symbol data (exactly `symbol_size`, zero-padded for the last
    source symbol).
- ESI `< K_block` = source packet; otherwise repair.

### 5.3 Transport header for every RaptorQ frame

```
generationIndex  = 0
totalGenerations = min(total_packet_count, 0xfff)   // informational
symbolIndex      = 31
isText           = input is text
isLastGeneration = (packet is the last in canonical order)
compressed       = preprocessing chose compression
dataLength       = len(preprocessed)
payload          = serialized EncodingPacket (4 + symbol_size = MTU bytes)
```

All packets therefore have identical payload length and identical
`dataLength`/flags (except `isLastGeneration` on the final one).

### 5.4 Decoder

```
decoder = Decoder::new(OTI)                 // same OTI derivation as 5.1
decoder.decode(EncodingPacket::deserialize(payload)) -> Option<Vec<u8>>
```

- Deduplicate frames by the 4-byte Payload ID before pushing.
- Reject a payload whose length differs from the first seen payload length.
- Only the transport payload is pushed (not the 8-byte header).
- The decoder returns the reassembled preprocessed bytes exactly once; then
  apply §4.3.
- Python binding will wrap the PyPI `raptorq` wheel; the exact Python surface
  (`Encoder.with_defaults` / `Decoder.with_defaults`) is validated against the
  Node fixtures in Phase 1. If `with_defaults` derives a different OTI, the
  implementation must construct the OTI above explicitly.

### 5.5 Python wheel adaptation

The PyPI `raptorq` wheel exposes only `with_defaults`. That OTI derivation
rounds the symbol size down to the symbol alignment (8 bytes for symbol sizes
>= 64) and chooses a sub-block count from a 10 MiB decoder memory budget. The
Python port therefore uses a symbol size `T_py <= MTU - 4` that the wheel can
represent, reconstructs the crate's OTI fields exactly (same K', partition and
memory heuristic), and pads/pre-transforms symbols so that the bytes on the
wire follow upstream's contiguous single-sub-block layout. Receivers infer the
symbol size from the payload length, so these packets remain interoperable with
upstream in both directions (verified by the Node fixtures).

## 6. Scheduling strategies (`fast-start`, `balanced`, `even-spread`)

Reference: `sender/raptorq_playback.ts`. Inputs are packet indexes classified by
`classifyRaptorQPackets` into `source` and `repair` lists (canonical order).
Default strategy: `balanced`.

- **source-first order** = `[...source, ...repair]`.
- **even order** (cumulative proportions, exact):
  ```
  acc = 0; si = 0; ri = 0; out = []
  while si < len(source):
      out.append(source[si]); si += 1; acc += len(repair)
      while ri < len(repair) and acc >= len(source):
          out.append(repair[ri]); ri += 1; acc -= len(source)
  out.extend(repair[ri:])
  ```
  Source gaps differ by at most 1; each index appears exactly once.

| strategy      | initialOrder | loopOrder    |
|---------------|--------------|--------------|
| `fast-start`  | source-first | source-first |
| `balanced`    | source-first | even         |
| `even-spread` | even         | even         |

Playback window (for a parallel tile count `p`, frame `f`, window `w`):
display cycle length = `ceil(order_len / p)`; while in the initial phase and
`f < cycle_len` use `initialOrder`, otherwise `loopOrder`; index
`(f % cycle_len) * p + tile`, deduplicated, skipping out-of-range. GIFs use
`loopOrder` only. The Python CLI displays one QR per frame (`p = 1`).

Deprecated `scheduleFrames` (legacy JS RLNC only, not ported) instead
round-robins symbol indexes 0..23 across a xoshiro128-shuffled generation order
seeded with `totalGenerations`.

## 7. QR capacity and encoding

Reference: `qr/qr_encode.ts` (`RS_BLOCK_TABLE`, capacity formula),
`protocol/profiles.ts`.

```
totalDataCodewords = sum(count * dataCodewords) over block groups in RS table
charCountBits      = 8 if version <= 9 else 16
maxByteCapacity    = floor((totalDataCodewords * 8 - (4 + charCountBits)) / 8)
maxPacketSize      = maxByteCapacity
maxPayloadSize     = maxPacketSize - 12          // 8 header + 4 CRC
raptorq symbolSize = maxPayloadSize - 4          // 4-byte Payload ID
```

ZXing writer byte input adds a 20-bit ECI overhead (`getMaxZXingWriterByteCapacity`);
the modern CLI path uses fast_qr/segno-style plain byte mode.

Profiles are `(version, ecc)` for version ∈ {10,15,20,25,30,35,40} and
ecc ∈ {L,M,Q,H}; web default V20-L, CLI default V10-M. The protocol carries no
profile: the receiver infers MTU from decoded payload length.

Max byte capacity (from the reference RS block table):

| V  | L    | M    | Q    | H    |
|----|------|------|------|------|
| 10 | 271  | 213  | 151  | 119  |
| 11 | 321  | 251  | 177  | 137  |
| 12 | 367  | 287  | 203  | 155  |
| 13 | 425  | 331  | 241  | 177  |
| 14 | 458  | 362  | 258  | 194  |
| 15 | 520  | 412  | 292  | 220  |
| 16 | 586  | 450  | 322  | 250  |
| 17 | 644  | 504  | 364  | 280  |
| 18 | 718  | 560  | 394  | 310  |
| 19 | 792  | 624  | 442  | 338  |
| 20 | 858  | 666  | 482  | 382  |
| 21 | 929  | 711  | 509  | 403  |
| 22 | 1003 | 779  | 565  | 439  |
| 23 | 1091 | 857  | 611  | 461  |
| 24 | 1171 | 911  | 661  | 511  |
| 25 | 1273 | 997  | 715  | 535  |
| 26 | 1367 | 1059 | 751  | 593  |
| 27 | 1465 | 1125 | 805  | 625  |
| 28 | 1528 | 1190 | 868  | 658  |
| 29 | 1628 | 1264 | 908  | 698  |
| 30 | 1732 | 1370 | 982  | 742  |
| 31 | 1840 | 1452 | 1030 | 790  |
| 32 | 1952 | 1538 | 1112 | 842  |
| 33 | 2068 | 1628 | 1168 | 898  |
| 34 | 2188 | 1722 | 1228 | 958  |
| 35 | 2303 | 1809 | 1283 | 983  |
| 36 | 2431 | 1911 | 1351 | 1051 |
| 37 | 2563 | 1989 | 1423 | 1093 |
| 38 | 2699 | 2099 | 1499 | 1139 |
| 39 | 2809 | 2213 | 1579 | 1219 |
| 40 | 2953 | 2331 | 1663 | 1273 |

QR encoding must be forced to **byte mode** (segno `mode="byte"`) so binary
packets with bytes 0x80–0xFF are preserved verbatim. Version/ECC come from the
selected profile; V10 is 57×57 modules (`4*version + 17`).

## 8. GIF export

Reference: `gif/gif_render.ts`, `apps/web/src/workers/gif.worker.ts`.

- Global 2-color palette: index 0 = white `(255,255,255)`, index 1 = black
  `(0,0,0)`; pixel classified black when `R+G+B < 384`.
- Full-frame images (no deltas), one frame per QR playback frame.
- Delay per frame in milliseconds (GIF stores centiseconds); default
  `FRAME_DELAY_MS = 200` in constants, GIF worker default 100 ms, clamped
  17..500 ms.
- Infinite loop (`repeat = 0` NETSCAPE 2.0 extension).
- Raster: 4-module quiet zone, integer scale, pure black/white, no
  anti-aliasing. GIF worker picks `scale = max(2, round(360 / (moduleCount+8)))`.
- Python implementation uses Pillow (`raptorqr[gif]`), one global palette,
  `duration` in ms, `loop=0`.

## 9. Terminal rendering and CLI

Reference: `packages/raptorqr-cli/src/terminal_raster.ts`,
`packages/raptorqr-cli/src/raptorqr.ts`, `@raptorqr/cli` README.

Rendering:
- Two QR module rows per terminal line via `█` (both dark), `▀` (top dark),
  `▄` (bottom dark), space (both light); odd final row treats the missing
  bottom module as light.
- Horizontal quiet zone: 4 spaces each side. Vertical quiet zone:
  `ceil(4/2) = 2` terminal lines top and bottom.
- Each line is wrapped in `\x1b[47m\x1b[30m` (white background, black
  foreground) and `\x1b[0m`; this makes it theme-independent.
- Screen control: alternate buffer `\x1b[?1049h` / `\x1b[?1049l`, clear
  `\x1b[2J\x1b[H`, hide cursor `\x1b[?25l`, show `\x1b[?25h`, redraw by moving
  up N lines `\x1b[NA` + column 0 (`\x1b[G`). The Python port uses a
  single-write cursor-home `\x1b[H` redraw instead, per the task.
- V10 QR: 57 modules → 65 columns wide, 29 QR lines + 4 quiet lines = 33 lines.

Upstream CLI behavior:
- Positional file argument: read bytes, `isText = false`, filename = basename,
  MIME from a fixed extension map (default `application/octet-stream`), always
  compress (`true`), always 10 FPS (`FPS_MS = 100`), V10-M, 201-byte MTU,
  10 % repair.
- No file argument: read all stdin, `isText = true` iff non-empty.
- Empty input: error exit 1.
- `-h`/`--help` prints help; `--serve`/`-s` starts the (out-of-scope) static
  web server with `--port` (default 3000, env `PORT`) and `--host`
  (default 0.0.0.0).
- Keys: `q`/`Q`/Ctrl-C quit. Reads keys from `/dev/tty` when stdin is a pipe.
- Canonical packet order is displayed (no playback reordering).

Python CLI extensions required by this project (design, not upstream):
`--fps`, `--version`, `--ecc`, `--strategy`, `--no-compress`, `--invert`,
`--filename`, `--mime`, `--gif <out.gif>`, plus `decode <input>` in Phase 4.
Defaults mirror the upstream CLI: V10, ECC M, 10 FPS, `balanced`, compression
on, repair 10 %.

MIME map (upstream): `.txt text/plain`, `.html text/html`, `.css text/css`,
`.js application/javascript`, `.ts application/typescript`,
`.json application/json`, `.xml application/xml`, `.csv text/csv`,
`.md text/markdown`, `.pdf application/pdf`, `.png image/png`,
`.jpg/.jpeg image/jpeg`, `.gif image/gif`, `.webp image/webp`,
`.svg image/svg+xml`, `.ico image/x-icon`, `.zip application/zip`,
`.gz application/gzip`, `.tar application/x-tar`, `.mp3 audio/mpeg`,
`.mp4 video/mp4`, `.wasm application/wasm`, `.bin application/octet-stream`.

## 10. Audited source files

- `packages/raptorqr-core/src/protocol/{constants,packet,crc32c,profiles}.ts`
- `packages/raptorqr-core/src/preprocess/compress.ts`
- `packages/raptorqr-core/src/sender/{preprocess_payload,raptorq_packetizer,raptorq_playback,scheduler,packetizer,parallel_striping}.ts`
- `packages/raptorqr-core/src/fec/{codec,raptorq_wasm}.ts`
- `packages/raptorqr-core/src/{reconstruct/assemble,qr/qr_encode,qr/qr_encoder,qr/qr_encoder_node,qr/frame_raster,qr/qr_decode,qr/decode_settings}.ts`
- `packages/raptorqr-core/src/gif/{gif_render,gif_parser}.ts`
- `packages/raptorqr-cli/src/{raptorqr,terminal_raster}.ts`
- `packages/raptorqr-raptorq-wasm/src/build_raptorq_wasm_colab.py`
- `apps/web/src/workers/{encode,decode,gif}.worker.ts`

## 11. Interop fixture contract (Phase 1)

Node-produced fixtures must be generated by the reference code path
(`packetizeRaptorQ` with `maxTransportPayloadSize = 201`, `repairPercent = 10`,
V10-M) and stored as JSON with base64 frames plus expected metadata:

1. Short UTF-8 text, uncompressed (`isText = true`, `compress = false`).
2. Compressible JSON with filename/MIME (`isText = false`, `compress = true`,
   e.g. `notes.json` / `application/json`).
3. Random 4 KB binary (`isText = false`, `compress = false` or incompressible).

Each fixture records: input bytes (base64), `isText`, filename, mime,
`dataLength`, `isCompressed`, `symbolSize`, and the canonical frame list.
Python → Node verification reuses the same harness in reverse.
