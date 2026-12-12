"""Tests of scripts/test_pyramid.py: declaration counting, inversions and the RC-escape rule (on a throwaway git repo)."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_pyramid as tp


class CountDeclarations(unittest.TestCase):
    def test_swift_counts_xctest_methods_and_swift_testing(self) -> None:
        text = """
        final class A: XCTestCase {
            func testOne() {}
            @MainActor func testTwo() async throws {}
            func testHelper(_ x: Int) {}
            // func testCommented() {}
            /*
            func testInBlock() {}
            */
        }
        @Test func three() {}
        @MainActor @Test func five() async {}
        @Test("named", arguments: [1, 2]) func four(x: Int) {}
        """
        self.assertEqual(tp.count_declarations(text, ".swift"), 5)

    def test_js_counts_it_and_test_variants_once(self) -> None:
        text = """
        it("a", () => {});
        test.skip("b", () => {});
        it.each([1, 2])("c %s", (n) => {});
        it.each([
          1,
        ])("d", () => {});
        describe("e", () => {});
        // it("commented", () => {});
        """
        self.assertEqual(tp.count_declarations(text, ".ts"), 4)

    def test_python_go_and_sql(self) -> None:
        self.assertEqual(
            tp.count_declarations("def test_a():\n    pass\nasync def test_b(): ...\ndef helper(): ...", ".py"), 2
        )
        go = "func TestA(t *testing.T) {}\nfunc TestMain(m *testing.M) {}\nfunc helper() {}"
        self.assertEqual(tp.count_declarations(go, ".go"), 1)
        self.assertEqual(tp.count_declarations("select 1;", ".sql"), 1)


class Globs(unittest.TestCase):
    def test_double_star_crosses_folders_and_star_does_not(self) -> None:
        self.assertTrue(tp.matches("worker/test/unit/a/b.test.ts", ["worker/test/unit/**/*.test.ts"]))
        self.assertTrue(tp.matches("worker/test/unit/b.test.ts", ["worker/test/unit/**/*.test.ts"]))
        self.assertFalse(tp.matches("worker/test/a/b.test.ts", ["worker/test/*.test.ts"]))


class Inversions(unittest.TestCase):
    def test_upper_layer_outnumbering_a_present_lower_layer(self) -> None:
        self.assertEqual(
            tp.inversions({"unit": 10, "integration": 20, "ui": 5, "e2e": 0}), [("integration", "unit", 10)]
        )

    def test_missing_middle_layer_is_skipped_but_missing_unit_is_not(self) -> None:
        self.assertEqual(tp.inversions({"unit": 10, "integration": 0, "ui": 5, "e2e": 0}), [])
        self.assertEqual(tp.inversions({"unit": 0, "integration": 3, "ui": 0, "e2e": 0}), [("integration", "unit", 3)])
        sql_only = {"unit": 0, "integration": 3, "ui": 0, "e2e": 0}
        self.assertEqual(tp.inversions(sql_only, unit_required=False), [])

    def test_check_fails_on_new_or_grown_gap_and_passes_a_shrunk_one(self) -> None:
        def counts(integration: int) -> tp.Counts:
            layers = {"unit": 10, "integration": integration, "ui": 0, "e2e": 0}
            return tp.Counts({"c": layers}, {"c": {lay: {} for lay in tp.LAYERS}}, {}, [], [])

        config = tp.Config([tp.Suite("c", "unit", ["x"])], [], {}, [], [])
        self.assertEqual(len(tp.check_counts(counts(12), config, ["c"])[0]), 1)
        config.baseline = {"c": {"integration>unit": 2}}
        self.assertEqual(tp.check_counts(counts(12), config, ["c"])[0], [])
        self.assertIn("grew", tp.check_counts(counts(13), config, ["c"])[0][0])
        failures, notes = tp.check_counts(counts(11), config, ["c"])
        self.assertEqual(failures, [])
        self.assertIn("shrank", notes[0])


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


class Escapes(unittest.TestCase):
    """The rule on real commits: a lower-layer test and a selection-map change in the fix commit."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "config", "user.email", "t@example.com")
        git(self.root, "config", "user.name", "t")
        (self.root / "unit").mkdir()
        (self.root / "ui").mkdir()
        (self.root / "ui" / "ThreadsUITests.swift").write_text("class T: XCTestCase { func testToggle() {} }\n")
        (self.root / "unit" / "ModelTests.swift").write_text("class M: XCTestCase { func testA() {} }\n")
        (self.root / "map.json").write_text("{}\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "base")
        self.config = tp.load_config(
            {
                "suites": [
                    {"component": "app", "layer": "unit", "include": ["unit/**"]},
                    {"component": "app", "layer": "ui", "include": ["ui/**"]},
                ],
                "selection_maps": ["map.json"],
            }
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def commit(self, message: str, *, unit_test: bool = False, map_change: bool = False) -> str:
        (self.root / "src.swift").write_text(message)
        if unit_test:
            (self.root / "unit" / "ModelTests.swift").write_text(
                "class M: XCTestCase { func testA() {}\n func testRegression() {} }\n"
            )
        if map_change:
            (self.root / "map.json").write_text(json.dumps({"threads": ["src.swift"]}))
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", message)
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=self.root, capture_output=True, text=True, check=True
        ).stdout.strip()

    def test_commit_without_trailer_is_not_checked(self) -> None:
        self.assertEqual(tp.check_escape(self.root, self.commit("fix: x"), self.config, None), [])

    def test_fix_needs_lower_layer_test_and_selection_change(self) -> None:
        sha = self.commit("fix: x\n\nRC-Escape: T/testToggle")
        failures = tp.check_escape(self.root, sha, self.config, None)
        self.assertEqual(len(failures), 2, failures)
        self.assertIn("adds no unit or integration test", failures[0])
        self.assertIn("changes no selection file", failures[1])

    def test_unit_test_alone_still_misses_the_selection_fix(self) -> None:
        sha = self.commit("fix: x\n\nRC-Escape: testToggle", unit_test=True)
        failures = tp.check_escape(self.root, sha, self.config, None)
        self.assertEqual(len(failures), 1, failures)
        self.assertIn("selection", failures[0])

    def test_complete_fix_passes(self) -> None:
        sha = self.commit("fix: x\n\nRC-Escape: ThreadsUITests/testToggle()", unit_test=True, map_change=True)
        self.assertEqual(tp.check_escape(self.root, sha, self.config, None), [])

    def test_unknown_test_name_fails(self) -> None:
        sha = self.commit("fix: x\n\nRC-Escape: testNoSuchThing", unit_test=True, map_change=True)
        self.assertIn("no test file", tp.check_escape(self.root, sha, self.config, None)[0])


if __name__ == "__main__":
    unittest.main()
