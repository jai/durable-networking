#!/usr/bin/env python3
"""Count each component's tests per layer, fail on a pyramid inversion, and check RC-escape fix commits.

One stdlib-only file, the same in every personal repo. The repo's own `test-layers.json` says which files run in which
layer: the globs follow the runner that executes them (package test target, vitest config, pytest/unittest pattern,
Xcode test plan), so a test's layer is where it runs, not what its name says.

  python3 -I scripts/test_pyramid.py count [--component C] [--files] [--json]
  python3 -I scripts/test_pyramid.py check [--component C]       # fails on an inversion that is new or grew
  python3 -I scripts/test_pyramid.py baseline                    # records the current inversion gaps
  python3 -I scripts/test_pyramid.py suspects [--component C]    # files that may sit in the wrong layer
  python3 -I scripts/test_pyramid.py escapes [--component C] [--range A..B]

Layers, lowest first: unit, integration, ui, e2e. A component is inverted when a layer has more tests than a lower
layer it has (unit counts even at zero, unless "no_unit" lists the component). `test-layers.json` "baseline" holds the inversions that existed when the
check started, with their gap (upper minus lower). `check` fails when an inversion is not in the baseline or its gap is
larger than recorded; a shrinking gap passes and asks for `baseline` to lock it in.

Escape rule: a test that first fails at a release candidate (RC) is fixed by a commit with the trailer
`RC-Escape: <test>` (a test function name, optionally prefixed with its class or file). That commit must add a test in a
lower layer than the escaped test (the lowest that can catch the bug), and change a push-selection file
("selection_maps" in test-layers.json) so pushes select it next time. `escapes` checks every such commit in the range:
`--range`, else the push event's commits in GitHub Actions, else the commits ahead of upstream plus HEAD.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

LAYERS = ("unit", "integration", "ui", "e2e")
CONFIG = "test-layers.json"
TRAILER = "RC-Escape"

# One pattern per language: a line that declares one test. Parameterised tests count once.
_SWIFT = re.compile(
    r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*(?:@Test\b"  # Swift Testing, after any other attribute
    r"|(?:(?:override|public|internal|final|open|nonisolated)\s+)*"
    r"func\s+test\w*\s*\(\s*\))"  # XCTest: test methods take no arguments
)
_JS = re.compile(
    r"^\s*(?:it|test)(?:\.(?:only|skip|todo|concurrent|sequential|fails|fixme|serial|each|for|skipIf|runIf)"
    r"(?:\([^)]*\))?)*\s*[(`]"
)
_PY = re.compile(r"^\s*(?:async\s+)?def\s+test\w*\s*\(")
_GO = re.compile(r"^func\s+(?:Test|Fuzz)\w*\s*\(\s*\w+\s+\*testing\.[TF]\s*\)")
_BATS = re.compile(r"^\s*@test\s")
PATTERNS = {
    ".swift": _SWIFT,
    ".ts": _JS,
    ".tsx": _JS,
    ".js": _JS,
    ".mjs": _JS,
    ".cjs": _JS,
    ".py": _PY,
    ".go": _GO,
    ".bats": _BATS,
}
# Files where the whole file is one test (an SQL assertion script).
WHOLE_FILE = {".sql"}
_C_LIKE = {".swift", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".go"}


def count_declarations(text: str, suffix: str) -> int:
    """Test declarations in one file's text. Comment lines (// and /* */ starting a line, # in Python) are skipped."""
    if suffix in WHOLE_FILE:
        return 1 if text.strip() else 0
    pattern = PATTERNS.get(suffix)
    if pattern is None:
        return 0
    total = 0
    in_block = False
    for line in text.splitlines():
        stripped = line.lstrip()
        if suffix in _C_LIKE:
            if in_block:
                if "*/" in stripped:
                    in_block = False
                continue
            if stripped.startswith("/*"):
                in_block = "*/" not in stripped
                continue
            if stripped.startswith("//"):
                continue
        elif stripped.startswith("#"):
            continue
        if pattern.match(line):
            total += 1
    return total


def _glob_to_regex(glob: str) -> re.Pattern[str]:
    """`**` crosses folders, `*` and `?` stay within one; the rest is literal."""
    out, i = [], 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif glob.startswith("**", i):
            out.append(".*")
            i += 2
        elif glob[i] == "*":
            out.append("[^/]*")
            i += 1
        elif glob[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(glob[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def matches(path: str, globs: list[str]) -> bool:
    return any(_glob_to_regex(g).match(path) for g in globs)


@dataclass
class Suite:
    component: str
    layer: str
    include: list[str]
    exclude: list[str] = field(default_factory=list)
    runner: str = ""

    def owns(self, path: str) -> bool:
        return matches(path, self.include) and not matches(path, self.exclude)


@dataclass
class Config:
    suites: list[Suite]
    selection_maps: list[str]
    baseline: dict[str, dict[str, int]]
    other: list[Suite]
    exclude: list[str]
    no_unit: list[str] = field(default_factory=list)

    def inversions(self, counts: Counts, component: str) -> list[tuple[str, str, int]]:
        return inversions(counts.by_layer[component], unit_required=component not in self.no_unit)

    @property
    def components(self) -> list[str]:
        seen: list[str] = []
        for suite in self.suites:
            if suite.component not in seen:
                seen.append(suite.component)
        return seen


def load_config(raw: dict[str, Any]) -> Config:
    def suites(items: list[dict[str, Any]], layered: bool) -> list[Suite]:
        out = []
        for item in items:
            layer = item.get("layer", "other")
            if layered and layer not in LAYERS:
                raise SystemExit(f"{CONFIG}: layer {layer!r} is not one of {', '.join(LAYERS)}")
            out.append(
                Suite(item["component"], layer, item["include"], item.get("exclude", []), item.get("runner", ""))
            )
        return out

    return Config(
        suites(raw["suites"], True),
        raw.get("selection_maps", []),
        raw.get("baseline", {}),
        suites(raw.get("other", []), False),
        raw.get("exclude", []),
        raw.get("no_unit", []),
    )


def git(*args: str, cwd: Path | None = None, check: bool = True) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    if check and result.returncode != 0:
        raise SystemExit(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


def tracked_files(root: Path) -> list[str]:
    return [p for p in git("ls-files", "-z", cwd=root).split("\0") if p]


@dataclass
class Counts:
    """Per component, per layer: the count and the files with their counts."""

    by_layer: dict[str, dict[str, int]]
    files: dict[str, dict[str, dict[str, int]]]
    other: dict[str, dict[str, int]]
    unowned: list[str]
    double: list[str]


Reader = Callable[[str], str]


def classify(paths: list[str], read: Reader, config: Config) -> Counts:
    """`read(path)` returns the file's text. Files no suite owns but that declare tests are reported as unowned."""
    by_layer = {c: dict.fromkeys(LAYERS, 0) for c in config.components}
    files: dict[str, dict[str, dict[str, int]]] = {c: {lay: {} for lay in LAYERS} for c in config.components}
    other: dict[str, dict[str, int]] = {}
    unowned, double = [], []
    for path in paths:
        suffix = Path(path).suffix
        if (suffix not in PATTERNS and suffix not in WHOLE_FILE) or matches(path, config.exclude):
            continue
        owners = [s for s in config.suites if s.owns(path)]
        others = [s for s in config.other if s.owns(path)]
        if not owners and not others:
            if suffix in PATTERNS and _looks_like_test_path(path) and count_declarations(read(path), suffix):
                unowned.append(path)
            continue
        n = count_declarations(read(path), suffix)
        if not n:
            continue
        if len({s.layer for s in owners}) > 1:
            double.append(path)
        for suite in owners:
            by_layer[suite.component][suite.layer] += n
            files[suite.component][suite.layer][path] = n
        for suite in others:
            other.setdefault(f"{suite.component}/{suite.layer}", {})[path] = n
    return Counts(by_layer, files, other, unowned, double)


def _looks_like_test_path(path: str) -> bool:
    name = Path(path).name
    return bool(
        re.search(r"(Tests?/|/tests?/|^tests?/|__tests__/)", path)
        or re.search(r"(Tests?\.swift|\.test\.\w+|\.spec\.\w+|_test\.(go|py)|^test_.*\.py)$", name)
    )


def inversions(layer_counts: dict[str, int], *, unit_required: bool = True) -> list[tuple[str, str, int]]:
    """(upper, lower, gap) for each pair where a higher layer outnumbers a lower one the component has.

    Unit counts even at zero, unless the component has no unit layer (`no_unit`: SQL that only runs in a database)."""
    found = []
    for i, lower in enumerate(LAYERS):
        if (lower != "unit" or not unit_required) and layer_counts[lower] == 0:
            continue
        for upper in LAYERS[i + 1 :]:
            gap = layer_counts[upper] - layer_counts[lower]
            if gap > 0:
                found.append((upper, lower, gap))
    return found


def pair_key(upper: str, lower: str) -> str:
    return f"{upper}>{lower}"


def check_counts(counts: Counts, config: Config, components: list[str]) -> tuple[list[str], list[str]]:
    """Failures and notes for the given components."""
    failures, notes = [], []
    for component in components:
        allowed = config.baseline.get(component, {})
        for upper, lower, gap in config.inversions(counts, component):
            key = pair_key(upper, lower)
            if key not in allowed:
                failures.append(
                    f"{component}: {upper} has {counts.by_layer[component][upper]} tests, more than {lower}'s "
                    f"{counts.by_layer[component][lower]} (a new inversion). Add {lower} tests or move {upper} tests "
                    f"down a layer: {sorted(counts.files[component][upper])[:10]}"
                )
            elif gap > allowed[key]:
                failures.append(
                    f"{component}: the {key} inversion grew from {allowed[key]} to {gap}. Cover the new {upper} "
                    f"behaviour with {lower} tests, or move {upper} tests down a layer."
                )
            elif gap < allowed[key]:
                notes.append(
                    f"{component}: the {key} gap shrank from {allowed[key]} to {gap}; run "
                    f"`python3 -I scripts/test_pyramid.py baseline` to lock it in."
                )
        current = {pair_key(u, lo) for u, lo, _ in config.inversions(counts, component)}
        notes.extend(
            f"{component}: the {key} inversion is gone; run the baseline command to drop it."
            for key in sorted(set(allowed) - current)
        )
    failures.extend(
        f"{path}: declares tests but no suite in {CONFIG} owns it; add it to the suite that runs it."
        for path in counts.unowned
    )
    failures.extend(f"{path}: two suites with different layers own it; it runs in one layer." for path in counts.double)
    return failures, notes


# ---- Wrong-layer suspects ------------------------------------------------------------------------------------------

# Resource use by language: real storage, processes, network, app hosts, the Worker runtime and wall-clock waits. A unit
# file that matches is a suspect for integration; an integration file that matches nothing is a suspect for unit.
# A heuristic for review, never a lint failure: shared helpers can hide or fake a resource.
RESOURCES = {
    "swift": re.compile(
        r"FileManager|UserDefaults\(suiteName|UserDefaults\.standard|URLSession\.shared|NWConnection|NWListener|"
        r"Process\(\)|sqlite3_|ModelContainer|DatabaseQueue|DatabasePool|UIApplication|NSApplication|"
        r"UIHostingController|NSHostingView|NSHostingController|ImageRenderer|UIWindow|NSWindow|Thread\.sleep|"
        r"Task\.sleep|temporaryDirectory|NSTemporaryDirectory|SecItem"
    ),
    "js": re.compile(
        r"cloudflare:|node:fs|from \"fs|node:child_process|node:net|node:http|createServer|miniflare|\bSELF\b|"
        r"setTimeout\([^)]*\d{3,}"
    ),
    "py": re.compile(r"subprocess|\bsocket\b|tempfile|sqlite3|http\.server|time\.sleep|TemporaryDirectory|\bopen\("),
    "go": re.compile(
        r"os\.(MkdirTemp|WriteFile|ReadFile|Create|Open)|t\.TempDir|net\.Listen|exec\.Command|httptest|time\.Sleep"
    ),
}
_LANG = {
    ".swift": "swift",
    ".ts": "js",
    ".tsx": "js",
    ".js": "js",
    ".mjs": "js",
    ".cjs": "js",
    ".py": "py",
    ".go": "go",
}


def suspects(counts: Counts, read: Reader) -> dict[str, dict[str, list[str]]]:
    out: dict[str, dict[str, list[str]]] = {}
    for component, layers in counts.files.items():
        unit_hits, quiet_integration = [], []
        for path in sorted(layers["unit"]):
            pattern = RESOURCES.get(_LANG.get(Path(path).suffix, ""))
            if pattern and (found := sorted(set(pattern.findall(read(path))))):
                unit_hits.append(f"{path} ({', '.join(found[:4])})")
        for path in sorted(layers["integration"]):
            pattern = RESOURCES.get(_LANG.get(Path(path).suffix, ""))
            if pattern and not pattern.search(read(path)):
                quiet_integration.append(path)
        out[component] = {"unit_using_resources": unit_hits, "integration_without_resources": quiet_integration}
    return out


# ---- RC escapes ---------------------------------------------------------------------------------------------------


def trailer_values(message: str) -> list[str]:
    return [m.strip() for m in re.findall(rf"^{TRAILER}:\s*(.+)$", message, flags=re.MULTILINE)]


def escape_commits(root: Path, range_: str | None) -> list[str]:
    """Commit hashes to check, oldest first."""
    if range_:
        return git("rev-list", "--reverse", range_, cwd=root).split()
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if event_path and Path(event_path).is_file():
        event = json.loads(Path(event_path).read_text())
        commits = [c["id"] for c in event.get("commits", []) if trailer_values(c.get("message", ""))]
        if event.get("commits"):
            for sha in commits:
                if not _has_parent(root, sha):
                    git("fetch", "--quiet", "--no-tags", "--depth=2", "origin", sha, cwd=root)
            return commits
    ahead = []
    if git("rev-parse", "--abbrev-ref", "@{upstream}", cwd=root, check=False).strip():
        ahead = git("rev-list", "--reverse", "@{upstream}..HEAD", cwd=root).split()
    head = git("rev-parse", "HEAD", cwd=root).strip()
    return ahead if head in ahead else [*ahead, head]


def _has_parent(root: Path, sha: str) -> bool:
    return (
        subprocess.run(["git", "cat-file", "-e", f"{sha}^"], cwd=root, capture_output=True, check=False).returncode == 0
    )


def _layer_of(path: str, config: Config) -> tuple[str, str] | None:
    for suite in config.suites:
        if suite.owns(path):
            return suite.component, suite.layer
    return None


def _counts_at(root: Path, rev: str, paths: list[str], config: Config) -> Counts:
    def read(path: str) -> str:
        return git("show", f"{rev}:{path}", cwd=root, check=False)

    return classify(paths, read, config)


def check_escape(root: Path, sha: str, config: Config, component: str | None) -> list[str]:
    """Failures for one commit's RC-Escape trailers. Empty when the commit has none or meets the rule."""
    message = git("show", "-s", "--format=%B", sha, cwd=root)
    names = trailer_values(message)
    if not names:
        return []
    short = sha[:10]
    if not _has_parent(root, sha):
        return [f"{short}: has {TRAILER} but its parent is not fetched; fetch it and run again."]
    changed = [p for p in git("diff", "--name-only", "--no-renames", f"{sha}^", sha, cwd=root).splitlines() if p]
    failures = []
    for name in names:
        method = re.split(r"[/.:]", name.replace("()", ""))[-1]
        if not method:
            failures.append(f"{short}: {TRAILER}: {name!r} names no test.")
            continue
        hits = git("grep", "-l", "-w", "-e", method, sha, "--", cwd=root, check=False).splitlines()
        where = [h.split(":", 1)[1] for h in hits]
        layered = [(p, owner) for p in where if (owner := _layer_of(p, config))]
        if component and not any(owner[0] == component for _, owner in layered):
            continue
        if not layered:
            failures.append(f"{short}: {TRAILER}: {name}: no test file in {CONFIG} declares {method}.")
            continue
        escaped_component, escaped_layer = max(
            (owner for _, owner in layered), key=lambda owner: LAYERS.index(owner[1])
        )
        rank = LAYERS.index(escaped_layer)
        below = LAYERS[:rank]
        if escaped_component in config.no_unit:
            below = tuple(layer for layer in below if layer != "unit")
        wanted = below or (escaped_layer,)
        test_files = [p for p in changed if _layer_of(p, config)]
        before = _counts_at(root, f"{sha}^", test_files, config)
        after = _counts_at(root, sha, test_files, config)
        added = {
            layer: sum(
                after.by_layer[c][layer] - before.by_layer[c][layer] for c in config.components if c in after.by_layer
            )
            for layer in wanted
        }
        if not any(n > 0 for n in added.values()):
            failures.append(
                f"{short}: {TRAILER}: {name} is a {escaped_component} {escaped_layer} test; the commit adds no "
                f"{' or '.join(wanted)} test. Add the lowest-layer test that fails without the fix."
            )
        if not config.selection_maps:
            continue
        if not any(matches(p, config.selection_maps) for p in changed):
            failures.append(
                f"{short}: {TRAILER}: {name}: the commit changes no selection file ({', '.join(config.selection_maps)})"
                f"; change the push selection so the change that broke {method} would have run it."
            )
    return failures


# ---- Commands -----------------------------------------------------------------------------------------------------


def _root() -> Path:
    return Path(git("rev-parse", "--show-toplevel").strip())


def _load(root: Path) -> tuple[dict[str, Any], Config]:
    path = root / CONFIG
    if not path.is_file():
        raise SystemExit(f"{path}: missing; it maps each test suite to its component and layer.")
    raw = json.loads(path.read_text())
    return raw, load_config(raw)


def _current_counts(root: Path, config: Config) -> Counts:
    def read(path: str) -> str:
        try:
            return (root / path).read_text(errors="replace")
        except OSError:
            return ""

    return classify(tracked_files(root), read, config)


def _components(config: Config, only: str | None) -> list[str]:
    if only and only not in config.components:
        raise SystemExit(f"{only}: not a component in {CONFIG} ({', '.join(config.components)})")
    return [only] if only else config.components


def cmd_count(args: argparse.Namespace) -> int:
    root = _root()
    _, config = _load(root)
    counts = _current_counts(root, config)
    components = _components(config, args.component)
    if args.json:
        payload: dict[str, Any] = {
            c: {
                "layers": counts.by_layer[c],
                "inversions": [{"upper": u, "lower": lo, "gap": g} for u, lo, g in config.inversions(counts, c)],
                "files": counts.files[c],
            }
            for c in components
        }
        payload["_other"] = counts.other
        payload["_unowned"] = counts.unowned
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0
    width = max(len(c) for c in components)
    print(f"{'component':<{width}}  " + "  ".join(f"{lay:>11}" for lay in LAYERS) + "  inversions")
    for c in components:
        inv = ", ".join(f"{pair_key(u, lo)} by {g}" for u, lo, g in config.inversions(counts, c)) or "-"
        print(f"{c:<{width}}  " + "  ".join(f"{counts.by_layer[c][lay]:>11}" for lay in LAYERS) + f"  {inv}")
        if args.files:
            for layer in LAYERS:
                for path, n in sorted(counts.files[c][layer].items()):
                    print(f"    {layer:<11} {n:>5}  {path}")
    for name, items in sorted(counts.other.items()):
        print(f"(not in the pyramid) {name}: {sum(items.values())} tests in {len(items)} files")
    for path in counts.unowned:
        print(f"(no suite) {path}")
    return 0


def cmd_suspects(args: argparse.Namespace) -> int:
    root = _root()
    _, config = _load(root)
    counts = _current_counts(root, config)

    def read(path: str) -> str:
        return (root / path).read_text(errors="replace")

    found = suspects(counts, read)
    found = {c: found[c] for c in _components(config, args.component)}
    if args.json:
        print(json.dumps(found, indent=2))
        return 0
    for component, groups in found.items():
        for group, paths in groups.items():
            print(f"{component} {group}: {len(paths)}")
            for path in paths:
                print(f"    {path}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    root = _root()
    _, config = _load(root)
    counts = _current_counts(root, config)
    failures, notes = check_counts(counts, config, _components(config, args.component))
    for note in notes:
        print(f"note: {note}")
    for failure in failures:
        print(f"error: {failure}", file=sys.stderr)
    if failures:
        print(f"test pyramid: {len(failures)} problem(s). Counts: python3 -I scripts/test_pyramid.py count --files")
        return 1
    print("test pyramid: no new or growing inversion.")
    return 0


def cmd_baseline(_: argparse.Namespace) -> int:
    root = _root()
    raw, config = _load(root)
    counts = _current_counts(root, config)
    raw["baseline"] = {
        c: {pair_key(u, lo): g for u, lo, g in config.inversions(counts, c)}
        for c in config.components
        if config.inversions(counts, c)
    }
    (root / CONFIG).write_text(json.dumps(raw, indent=2) + "\n")
    print(json.dumps(raw["baseline"], indent=2))
    return 0


def cmd_escapes(args: argparse.Namespace) -> int:
    root = _root()
    _, config = _load(root)
    component = args.component
    if component:
        _components(config, component)
    commits = escape_commits(root, args.range)
    failures = [f for sha in commits for f in check_escape(root, sha, config, component)]
    for failure in failures:
        print(f"error: {failure}", file=sys.stderr)
    checked = sum(1 for sha in commits if trailer_values(git("show", "-s", "--format=%B", sha, cwd=root)))
    print(f"RC escapes: {checked} {TRAILER} commit(s) of {len(commits)} checked, {len(failures)} problem(s).")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("count", help="tests per component and layer")
    p.add_argument("--component")
    p.add_argument("--files", action="store_true", help="list each file with its count")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=cmd_count)
    p = sub.add_parser("suspects", help="files that may sit in the wrong layer (a heuristic, never a failure)")
    p.add_argument("--component")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=cmd_suspects)
    p = sub.add_parser("check", help="fail on a new or growing inversion")
    p.add_argument("--component")
    p.set_defaults(run=cmd_check)
    p = sub.add_parser("baseline", help="record the current inversions in test-layers.json")
    p.set_defaults(run=cmd_baseline)
    p = sub.add_parser("escapes", help=f"check {TRAILER} fix commits")
    p.add_argument("--component")
    p.add_argument("--range", help="a git revision range, such as origin/main..HEAD")
    p.set_defaults(run=cmd_escapes)
    args = parser.parse_args(argv)
    run: Callable[[argparse.Namespace], int] = args.run
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
