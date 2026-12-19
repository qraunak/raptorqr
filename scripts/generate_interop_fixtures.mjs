#!/usr/bin/env node
// Generate golden interop fixtures from the upstream Node implementation.
//
// Usage: node scripts/generate_interop_fixtures.mjs
//
// Requires npm/tsx (installed automatically into .cache/node-interop) and the
// read-only reference checkout at _ref/RaptorQR.

import fs from 'node:fs';
import path from 'node:path';
import { repoRoot, runHarness } from './_interop.mjs';

const root = repoRoot();
const fixturesDir = path.join(root, 'tests', 'fixtures');
const workDir = path.join(root, '.cache', 'interop-fixtures');
fs.mkdirSync(fixturesDir, { recursive: true });
fs.mkdirSync(workDir, { recursive: true });

const utf8 = new TextEncoder();

function deterministicRandom(length) {
  let state = 0x12345678;
  const out = new Uint8Array(length);
  for (let i = 0; i < length; i++) {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    out[i] = state >>> 24;
  }
  return out;
}

const jsonPayload = utf8.encode(
  JSON.stringify({
    project: 'raptorqr',
    purpose: 'wire-compatibility fixture',
    tags: ['qr', 'raptorq', 'fountain-code', 'interop'],
    nested: {
      repeat: 'compressible payload '.repeat(20),
      numbers: Array.from({ length: 40 }, (_, i) => i * 3),
    },
  }),
);

const specs = [
  {
    name: 'short_text_uncompressed',
    description: 'Short UTF-8 text, text mode, compression disabled',
    data: utf8.encode('RaptorQR interop fixture: the quick brown fox jumps over the lazy dog. ✓\n'),
    is_text: true,
    compress: false,
    filename: null,
    mime_type: null,
    mtu: 201,
    repair_percent: 10,
  },
  {
    name: 'json_compressed_metadata',
    description: 'Compressible JSON file with filename/MIME metadata',
    data: jsonPayload,
    is_text: false,
    compress: true,
    filename: 'notes.json',
    mime_type: 'application/json',
    mtu: 201,
    repair_percent: 10,
  },
  {
    name: 'random_4k_binary',
    description: 'Incompressible 4 KB binary blob with filename/MIME metadata',
    data: deterministicRandom(4096),
    is_text: false,
    compress: false,
    filename: 'blob.bin',
    mime_type: 'application/octet-stream',
    mtu: 201,
    repair_percent: 10,
  },
];

const specsPath = path.join(workDir, 'specs.json');
const outPath = path.join(workDir, 'results.json');
fs.writeFileSync(
  specsPath,
  JSON.stringify(
    specs.map((spec) => ({ ...spec, data_base64: Buffer.from(spec.data).toString('base64') })),
    null,
    2,
  ),
);

const harness = String.raw`
import { readFileSync, writeFileSync } from 'node:fs';
import { initSync } from '@raptorqr/raptorq-wasm';
import { packetizeRaptorQ } from '@raptorqr/core/sender/raptorq_packetizer';

initSync({ module: readFileSync(process.env.RAPTORQ_WASM!) });
const specs = JSON.parse(readFileSync(process.env.INTEROP_SPECS!, 'utf8'));
const results = [];
for (const spec of specs) {
  const data = Uint8Array.from(Buffer.from(spec.data_base64, 'base64'));
  const result = await packetizeRaptorQ(
    data,
    spec.is_text,
    spec.compress,
    spec.filename ?? undefined,
    spec.mime_type ?? undefined,
    { maxTransportPayloadSize: spec.mtu, repairPercent: spec.repair_percent },
  );
  results.push({
    name: spec.name,
    data_length: result.dataLength,
    is_compressed: result.isCompressed,
    symbol_size: result.symbolSize,
    total_generations: result.totalGenerations,
    source_packet_indices: result.sourcePacketIndices,
    repair_packet_indices: result.repairPacketIndices,
    frames: result.packets.map((packet: Uint8Array) => Buffer.from(packet).toString('base64')),
  });
}
writeFileSync(process.env.INTEROP_OUT!, JSON.stringify(results, null, 2));
`;

runHarness(harness, { INTEROP_SPECS: specsPath, INTEROP_OUT: outPath });

const results = JSON.parse(fs.readFileSync(outPath, 'utf8'));
for (const spec of specs) {
  const result = results.find((entry) => entry.name === spec.name);
  if (!result) throw new Error(`missing harness result for ${spec.name}`);
  const fixture = {
    name: spec.name,
    description: spec.description,
    mtu: spec.mtu,
    repair_percent: spec.repair_percent,
    input: {
      data_base64: Buffer.from(spec.data).toString('base64'),
      is_text: spec.is_text,
      compress: spec.compress,
      filename: spec.filename,
      mime_type: spec.mime_type,
    },
    expected: {
      data_length: result.data_length,
      is_compressed: result.is_compressed,
      symbol_size: result.symbol_size,
      total_generations: result.total_generations,
      source_packet_indices: result.source_packet_indices,
      repair_packet_indices: result.repair_packet_indices,
    },
    frames: result.frames,
  };
  const target = path.join(fixturesDir, `${spec.name}.json`);
  fs.writeFileSync(target, JSON.stringify(fixture, null, 2) + '\n');
  console.log(`wrote ${path.relative(root, target)} (${fixture.frames.length} frames)`);
}
