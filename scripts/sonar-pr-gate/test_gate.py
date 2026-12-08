import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path

import gate
from new_code import Measures, added_lines, parse_added_lines


def measures(new_lines=100, duplicated=0, to_cover=100, covered=100):
    return Measures(new_lines=new_lines, duplicated=duplicated, to_cover=to_cover, covered=covered)


class DiffTest(unittest.TestCase):
    def test_hunks_map_to_new_line_numbers(self):
        diff = (
            "diff --git a b\n--- a\n+++ src/a.ts\n"
            "@@ -1 +1 @@\n-x\n+y\n"
            "@@ -5,0 +6,2 @@\n+++ i\n+z\n"
            "@@ -9,2 +10,0 @@\n-q\n-r\n"
        )
        self.assertEqual(parse_added_lines(diff), {"src/a.ts": {1, 6, 7}})

    def test_deleted_files_have_no_new_lines(self):
        diff = "diff --git a b\n--- a.ts\n+++ /dev/null\n@@ -1,2 +0,0 @@\n-x\n-y\n"
        self.assertEqual(parse_added_lines(diff), {})

    def test_paths_are_relative_to_the_analysed_directory(self):
        with tempfile.TemporaryDirectory() as root:
            def git(*arguments):
                subprocess.run(
                    ["git", "-C", root, "-c", "user.name=t", "-c", "user.email=t@t",
                     "-c", "commit.gpgsign=false", *arguments],
                    check=True, capture_output=True,
                )

            git("init", "--quiet")
            app = Path(root, "app")
            app.mkdir()
            (app / "with space.ts").write_text("one\n")
            Path(root, "outside.ts").write_text("one\n")
            git("add", "-A")
            git("commit", "--quiet", "-m", "base")
            (app / "with space.ts").write_text("one\ntwo\n")
            Path(root, "outside.ts").write_text("two\n")
            git("commit", "--quiet", "-am", "head")
            self.assertEqual(added_lines(str(app)), {"with space.ts": {2}})


class MeasuresTest(unittest.TestCase):
    def test_only_added_lines_count_towards_coverage_and_duplication(self):
        result = Measures()
        result.add("a.ts", [
            {"line": 1, "lineHits": 0},
            {"line": 2, "lineHits": 3, "conditions": 2, "coveredConditions": 1},
            {"line": 3, "lineHits": 0, "duplicated": True},
            {"line": 4},
        ], {2, 3, 4})
        self.assertEqual((result.new_lines, result.to_cover, result.covered), (3, 4, 2))
        self.assertEqual(result.uncovered, {"a.ts": [2, 3]})
        self.assertAlmostEqual(result.duplication, 100 / 3)

    def test_coverage_is_unknown_without_executable_lines(self):
        self.assertIsNone(Measures(new_lines=40).coverage)


class VerdictTest(unittest.TestCase):
    def test_only_issues_absent_from_the_base_are_introduced(self):
        current = [{"key": "old"}, {"key": "new"}]
        self.assertEqual(gate.introduced(current, ["old", "fixed"]), [{"key": "new"}])

    def test_one_new_issue_fails_even_a_small_change(self):
        self.assertEqual(len(gate.failures([{}], measures(new_lines=1, covered=0), True)), 1)

    def test_small_changes_ignore_coverage_and_duplication(self):
        self.assertEqual(gate.failures([], measures(new_lines=19, duplicated=19, covered=0), True), [])

    def test_thresholds_are_inclusive(self):
        self.assertEqual(gate.failures([], measures(duplicated=3, covered=80), True), [])
        self.assertEqual(len(gate.failures([], measures(duplicated=4, covered=79), True)), 2)

    def test_coverage_is_not_enforced_without_a_report(self):
        self.assertEqual(gate.failures([], measures(covered=0), False), [])


class AnnotationTest(unittest.TestCase):
    def test_analyser_text_cannot_inject_workflow_commands(self):
        output = io.StringIO()
        issue = {"component": "pr-gate:a,b.ts", "line": 3, "message": "50%\n::add-mask::x"}
        with contextlib.redirect_stdout(output):
            gate.annotate("error", "app", issue, "typescript:S1")
        self.assertEqual(
            output.getvalue(),
            "::error file=app/a%2Cb.ts,line=3,title=typescript%3AS1::50%25%0A::add-mask::x\n",
        )


if __name__ == "__main__":
    unittest.main()
