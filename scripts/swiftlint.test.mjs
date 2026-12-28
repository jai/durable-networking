import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { appendFileSync, copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

const root = join(import.meta.dirname, "..");
const configs = [".swiftlint.yml", ".swiftlint/common.yml"];

function fixture(t) {
  const dir = mkdtempSync(join(tmpdir(), "swiftlint-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  mkdirSync(join(dir, ".swiftlint"), { recursive: true });
  mkdirSync(join(dir, "scripts"));
  for (const file of ["scripts/apple-lint.mjs", ".apple-lint.json", ...configs]) {
    copyFileSync(join(root, file), join(dir, file));
  }
  return dir;
}

function check(dir) {
  const command = ["scripts/apple-lint.mjs", "--check-swiftlint"];
  return spawnSync(process.execPath, command, { cwd: dir, encoding: "utf8" });
}

test("SwiftLint checks pinned rules without a download", (t) => {
  const dir = fixture(t);
  const result = check(dir);
  assert.equal(result.status, 0, result.stderr);
  for (const file of configs.slice(1)) {
    appendFileSync(join(dir, file), "# changed\n");
    const changed = check(dir);
    assert.equal(changed.status, 1);
    assert.match(changed.stderr, /SHA-256/);
    copyFileSync(join(root, file), join(dir, file));
  }
});

test("missing SwiftLint configs fail before lint", (t) => {
  const dir = fixture(t);
  for (const file of configs) {
    rmSync(join(dir, file));
    const result = check(dir);
    assert.equal(result.status, 1);
    assert.ok(result.stderr.includes("missing " + file));
    copyFileSync(join(root, file), join(dir, file));
  }
});

test("a remote parent or a stale apple-lint version fails the check", (t) => {
  const dir = fixture(t);
  const config = join(dir, ".swiftlint.yml");
  writeFileSync(config, "parent_config: https://example.invalid/config.yml\n");
  const remote = check(dir);
  assert.equal(remote.status, 1);
  assert.match(remote.stderr, /only parent/);
  copyFileSync(join(root, ".swiftlint.yml"), config);

  appendFileSync(config, 'child_config: https://example.invalid/child.yml\n');
  const child = check(dir);
  assert.equal(child.status, 1);
  assert.match(child.stderr, /only parent/);
  copyFileSync(join(root, ".swiftlint.yml"), config);

  const pin = join(dir, ".apple-lint.json");
  const settings = JSON.parse(readFileSync(pin, "utf8"));
  settings.version = "v0.0.0";
  writeFileSync(pin, JSON.stringify(settings));
  const stale = check(dir);
  assert.equal(stale.status, 1);
  assert.match(stale.stderr, /pins v0\.0\.0/);
});

test("SwiftLint applies the local parent without a remote config", (t) => {
  const dir = fixture(t);
  mkdirSync(join(dir, "Sources"));
  writeFileSync(join(dir, "Sources/Probe.swift"), "let probe = 1\n");
  const guard = check(dir);
  assert.equal(guard.status, 0, guard.stderr);
  const result = spawnSync("swiftlint", ["lint", "--strict", "--quiet", "--config", ".swiftlint.yml"], {
    cwd: dir,
    encoding: "utf8",
  });
  assert.equal(result.status, 0, result.stderr);
  assert.doesNotMatch(result.stdout + result.stderr, /Unable to load remote config/);
});
