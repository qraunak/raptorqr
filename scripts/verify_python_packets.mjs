#!/usr/bin/env node
// Decode Python-generated RaptorQR frames with the upstream Node decoder.
//
// Usage: node scripts/verify_python_packets.mjs <input.json> <output.json>
//
// input.json:
//   { frames: [base64...], is_text, compressed }
// output.json:
//   { ok: true, data_base64, filename, mime_type }
//
// Requires npm/tsx (installed automatically into .cache/node-interop).

import fs from 'node:fs';
import path from 'node:path';
import { repoRoot, runHarness } from './_interop.mjs';

const [inputPath, outputPath] = process.argv.slice(2);
if (!inputPath || !outputPath) {
  console.error('usage: verify_python_packets.mjs <input.json> <output.json>');
  process.exit(2);
}

const root = repoRoot();
const resolvedInput = path.resolve(inputPath);
const resolvedOutput = path.resolve(outputPath);

const harness = String.raw`
import { readFileSync, writeFileSync } from 'node:fs';
import { initSync } from '@raptorqr/raptorq-wasm';
import { RaptorQWasmDecoder } from '@raptorqr/core/fec/raptorq_wasm';
import { parsePacket } from '@raptorqr/core/protocol/packet';
import { inflateSync } from 'fflate';

initSync({ module: readFileSync(process.env.RAPTORQ_WASM!) });
const input = JSON.parse(readFileSync(process.env.INTEROP_IN!, 'utf8'));

let decoder: any = null;
let preprocessed: Uint8Array | null = null;
for (const frameBase64 of input.frames) {
  const frame = Uint8Array.from(Buffer.from(frameBase64, 'base64'));
  const { header, payload } = parsePacket(frame);
  if (!decoder) {
    decoder = await RaptorQWasmDecoder.create(header.dataLength, payload.length);
  }
  const decoded = decoder.push(payload);
  if (decoded) {
    preprocessed = decoded;
    break;
  }
}

if (!preprocessed) {
  writeFileSync(process.env.INTEROP_OUT!, JSON.stringify({ ok: false, error: 'incomplete' }));
  process.exit(3);
}

let data = preprocessed;
if (input.compressed) data = inflateSync(data);

let filename: string | null = null;
let mime: string | null = null;
if (!input.is_text && data.length >= 2) {
  const nameLength = data[0]!;
  if (data.length >= 2 + nameLength) {
    const mimeLength = data[1 + nameLength]!;
    const metaEnd = 2 + nameLength + mimeLength;
    if (data.length >= metaEnd) {
      filename = new TextDecoder().decode(data.slice(1, 1 + nameLength)) || null;
      mime = new TextDecoder().decode(data.slice(2 + nameLength, metaEnd)) || null;
      data = data.slice(metaEnd);
    }
  }
}

writeFileSync(
  process.env.INTEROP_OUT!,
  JSON.stringify({
    ok: true,
    data_base64: Buffer.from(data).toString('base64'),
    filename,
    mime_type: mime,
  }),
);
`;

runHarness(harness, { INTEROP_IN: resolvedInput, INTEROP_OUT: resolvedOutput });
if (!fs.existsSync(resolvedOutput)) {
  console.error(`verifier did not write ${resolvedOutput}`);
  process.exit(1);
}
console.log(`wrote ${path.relative(root, resolvedOutput)}`);
