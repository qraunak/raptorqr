// Shared bootstrap for the Node-based interop harness.
//
// The reference implementation is TypeScript and its packages are pnpm
// workspace packages, so this helper copies the needed packages out of the
// read-only _ref checkout into a scratch directory, installs the handful of
// runtime deps, and runs harness snippets with tsx.

import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export function repoRoot() {
  return path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
}

export function referenceRoot(root = repoRoot()) {
  const ref = path.join(root, '_ref', 'RaptorQR');
  if (!fs.existsSync(path.join(ref, 'packages', 'raptorqr-core', 'src'))) {
    throw new Error(`RaptorQR reference checkout not found at ${ref}`);
  }
  return ref;
}

function linkPackage(harness, scopedDir, packageName, sourceDir) {
  const link = path.join(scopedDir, packageName);
  fs.rmSync(link, { force: true, recursive: true });
  const target = path.relative(scopedDir, sourceDir);
  fs.symlinkSync(target, link, 'dir');
}

export function ensureHarness(root = repoRoot()) {
  const ref = referenceRoot(root);
  const harness = path.join(root, '.cache', 'node-interop');
  const packagesDir = path.join(harness, 'packages');
  const scopedDir = path.join(harness, 'node_modules', '@raptorqr');

  fs.mkdirSync(packagesDir, { recursive: true });
  fs.mkdirSync(scopedDir, { recursive: true });

  for (const name of ['raptorqr-core', 'raptorqr-raptorq-wasm']) {
    const source = path.join(ref, 'packages', name);
    const target = path.join(packagesDir, name);
    fs.rmSync(target, { force: true, recursive: true });
    fs.cpSync(source, target, { recursive: true });
  }

  const packageJson = path.join(harness, 'package.json');
  if (!fs.existsSync(packageJson)) {
    fs.writeFileSync(
      packageJson,
      JSON.stringify(
        {
          name: 'raptorqr-interop-harness',
          private: true,
          type: 'module',
          dependencies: { fflate: '^0.8.2' },
          devDependencies: { tsx: '^4.19.0', typescript: '^5.6.0' },
        },
        null,
        2,
      ) + '\n',
    );
  }

  const tsx = path.join(harness, 'node_modules', '.bin', 'tsx');
  if (!fs.existsSync(tsx)) {
    execFileSync('npm', ['install', '--no-audit', '--no-fund'], {
      cwd: harness,
      stdio: 'inherit',
    });
  }

  linkPackage(harness, scopedDir, 'core', path.join(packagesDir, 'raptorqr-core'));
  linkPackage(
    harness,
    scopedDir,
    'raptorq-wasm',
    path.join(packagesDir, 'raptorqr-raptorq-wasm'),
  );

  return {
    harness,
    tsx,
    wasm: path.join(
      packagesDir,
      'raptorqr-raptorq-wasm',
      'src',
      'wasm',
      'raptorqr_raptorq_wasm_bg.wasm',
    ),
  };
}

export function runHarness(source, env = {}) {
  const { harness, tsx, wasm } = ensureHarness();
  const file = path.join(harness, 'harness.ts');
  fs.writeFileSync(file, source);
  execFileSync(tsx, [file], {
    cwd: harness,
    stdio: 'inherit',
    env: { ...process.env, RAPTORQ_WASM: wasm, ...env },
  });
}
