#!/usr/bin/env node
// Runs the apple-lint release that .apple-lint.json pins. The download is checked against the pinned SHA-256 and kept
// in ~/.cache/apple-lint. Adapted from bin/launch.mjs in https://github.com/jai/apple-lint.
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";

const root = join(import.meta.dirname, "..");
const { version, sha256 } = JSON.parse(readFileSync(join(root, ".apple-lint.json"), "utf8"));
if (!/^v\d+\.\d+\.\d+$/.test(version) || !/^[0-9a-f]{64}$/.test(sha256)) {
  throw new Error(
    '.apple-lint.json: pin "version" (vX.Y.Z) and "sha256" (SHA256SUMS of that release)',
  );
}
const matches = (bytes, expected) => createHash("sha256").update(bytes).digest("hex") === expected;

async function download(url, expected) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`);
  const bytes = Buffer.from(await response.arrayBuffer());
  if (!matches(bytes, expected)) throw new Error(`${url}: SHA-256 mismatch`);
  return bytes;
}

// The checker checksum in .apple-lint.json covers only bin/apple-lint.mjs.
// To upgrade, bump that pin and the versions and upstream SHA-256 values below.
// Run `mise exec node@24 -- node scripts/apple-lint.mjs --update-swiftlint`
// and commit the regenerated rules with the pins.
const swiftLint = {
  version: "v1.2.0",
  sha256: "2ac8ddd8aec5db3f0973e27756a4b3f3d4f7d3b37b25ec4b2b50431ae33394d3",
};

function readConfig(path) {
  if (!existsSync(join(root, path))) {
    throw new Error(`SwiftLint: missing ${path}. Restore the checked-in config before linting.`);
  }
  return readFileSync(join(root, path));
}

async function swiftLintConfig(update) {
  if (version !== swiftLint.version) {
    throw new Error(`SwiftLint: .apple-lint.json pins ${version}, but the shared rules pin ${swiftLint.version}`);
  }
  const parent = ".swiftlint/common.yml";
  if (update) {
    const url = `https://raw.githubusercontent.com/jai/apple-lint/${version}/swiftlint/common.yml`;
    const shared = await download(url, swiftLint.sha256);
    mkdirSync(dirname(join(root, parent)), { recursive: true });
    writeFileSync(join(root, parent), shared);
  }

  const config = readConfig(".swiftlint.yml").toString();
  const parents = config.match(/^[ \t]*["']?(?:parent|child)_config["']?\s*:.*$/gm) ?? [];
  if (parents.length !== 1 || parents[0].trim() !== `parent_config: ${parent}`) {
    throw new Error(`SwiftLint: .swiftlint.yml must use ${parent} as its only parent`);
  }
  if (!matches(readConfig(parent), swiftLint.sha256)) {
    throw new Error(`SwiftLint: ${parent} does not match the ${version} SHA-256`);
  }
}

const mode = process.argv[2];
if (mode === "--check-swiftlint" || mode === "--update-swiftlint") {
  await swiftLintConfig(mode === "--update-swiftlint");
} else {
  await runAppleLint();
}

async function runAppleLint() {
  const file = join(
    process.env.XDG_CACHE_HOME ?? join(homedir(), ".cache"),
    "apple-lint",
    version,
    "apple-lint.mjs",
  );

  if (!existsSync(file) || !matches(readFileSync(file), sha256)) {
    const url = `https://raw.githubusercontent.com/jai/apple-lint/${version}/bin/apple-lint.mjs`;
    const bytes = await download(url, sha256);
    mkdirSync(dirname(file), { recursive: true });
    writeFileSync(`${file}.${process.pid}`, bytes);
    renameSync(`${file}.${process.pid}`, file);
  }
  const { status } = spawnSync(process.execPath, [file, "--root", root, ...process.argv.slice(2)], {
    stdio: "inherit",
  });
  process.exitCode = status ?? 1;
}
