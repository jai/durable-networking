#!/usr/bin/env node
// Runs the apple-lint release that .apple-lint.json pins. The download is checked against the pinned SHA-256 and kept
// in ~/.cache/apple-lint. This is a copy of bin/launch.mjs in https://github.com/jai/apple-lint.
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
const file = join(
  process.env.XDG_CACHE_HOME ?? join(homedir(), ".cache"),
  "apple-lint",
  version,
  "apple-lint.mjs",
);
const matches = (bytes) => createHash("sha256").update(bytes).digest("hex") === sha256;

if (!existsSync(file) || !matches(readFileSync(file))) {
  const url = `https://raw.githubusercontent.com/jai/apple-lint/${version}/bin/apple-lint.mjs`;
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`);
  const bytes = Buffer.from(await response.arrayBuffer());
  if (!matches(bytes)) throw new Error(`${url}: its SHA-256 is not the one .apple-lint.json pins`);
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(`${file}.${process.pid}`, bytes);
  renameSync(`${file}.${process.pid}`, file);
}
const { status } = spawnSync(process.execPath, [file, "--root", root, ...process.argv.slice(2)], {
  stdio: "inherit",
});
process.exitCode = status ?? 1;
