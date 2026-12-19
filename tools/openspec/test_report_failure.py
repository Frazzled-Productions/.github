"""Tests for report-failure.sh (fail <what> <why>), run for real under bash with a fake gh.

Run: python3 -m unittest discover -s tools/openspec -p 'test_*.py'

The failing step must end with the real error (not the generic reason alone), and the issue must open
with it, so the step's echoed script source is never taken for the error (roast-conductor #186,
run 39938831804, where the only error in the job log was "Archiving or the checks failed").
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fakegh  # noqa: E402

REPORTER = HERE / "report-failure.sh"
FIXTURE_186 = HERE / "fixtures" / "issue-186-archive.log"
HEADER = "Why the OpenSpec archive failed"
NOTE = "The script printed at the start of each step is its source, not output."
RUN_URL = "https://github.com/Frazzled-Productions/example/actions/runs/1"


class Reporter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.env = {**fakegh.install(self.dir), "GITHUB_REPOSITORY": "Frazzled-Productions/example",
                    "RUN_URL": RUN_URL, "BASE": "main"}

    def tearDown(self):
        self.tmp.cleanup()

    def report(self, what, why, log_text, issues="[]"):
        (self.dir / "out.log").write_text(log_text, encoding="utf-8")
        script = 'set +e -uo pipefail; source "$1"; cat "$2" >> "$LOG"; fail "$3" "$4"'
        proc = subprocess.run(["bash", "-c", script, "bash", str(REPORTER), str(self.dir / "out.log"), what, why],
                              env={**self.env, "FAKE_GH_ISSUES": issues}, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        return proc.stdout.splitlines()

    def tail_block(self, lines):
        """The lines from the last header to the end; asserts the header is there."""
        starts = [i for i, line in enumerate(lines) if HEADER in line]
        self.assertTrue(starts, "no 'Why' block in:\n" + "\n".join(lines))
        return lines[starts[-1]:]

    def body(self, verb):
        call = next(c for c in fakegh.calls(self.dir) if c[:2] == ["issue", verb])
        return fakegh.option(call, "--body")

    def test_186_log_ends_with_the_real_error(self):
        lines = self.report("watch-screenshot-layout", "Archiving or the checks failed (output below).",
                          FIXTURE_186.read_text(encoding="utf-8"))
        block = self.tail_block(lines)
        self.assertEqual(block[-1], NOTE)
        self.assertEqual(block[-2], "Issue: " + fakegh.ISSUE_URL)
        errors = [line for line in block if line.startswith("::error")]
        self.assertTrue(any("Archiving or the checks failed" in e for e in errors))
        problem = [e for e in errors if "2 incomplete tasks (9/11 completed)" in e]
        self.assertEqual(len(problem), 1, errors)
        self.assertTrue(problem[0].startswith("::error::PROBLEM: openspec validate --archived failed"))
        self.assertIn("%0A", problem[0])  # one annotation, its lines encoded, not one command per line
        self.assertNotIn("Specs updated successfully", "\n".join(block))  # only the error, not the whole log

    def test_186_issue_opens_with_the_real_error(self):
        self.report("watch-screenshot-layout", "Archiving or the checks failed (output below).",
                  FIXTURE_186.read_text(encoding="utf-8"))
        create = next(c for c in fakegh.calls(self.dir) if c[:2] == ["issue", "create"])
        self.assertEqual(fakegh.option(create, "--title"), "OpenSpec archive failed: watch-screenshot-layout")
        body = self.body("create")
        why, problem, run = body.index("## Why it failed"), body.index("2 incomplete tasks (9/11 completed)"), body.index("Run: " + RUN_URL)
        self.assertLess(why, problem)
        self.assertLess(problem, run)
        self.assertLess(run, body.index("<details>"))
        self.assertIn("unticked task", body[body.index("</details>"):])  # the common causes include it
        self.assertNotIn("usually", body)
        self.assertNotIn("✓ spec/alarms", body)

    def test_second_failure_edits_the_issue_in_place(self):
        issues = json.dumps([{"number": 7, "title": "OpenSpec archive failed: watch-screenshot-layout"}])
        lines = self.report("watch-screenshot-layout", "Archiving or the checks failed (output below).",
                          FIXTURE_186.read_text(encoding="utf-8"), issues)
        verbs = [c[:2] for c in fakegh.calls(self.dir)]
        self.assertNotIn(["issue", "create"], verbs)
        self.assertNotIn(["issue", "comment"], verbs)  # one notice, never a comment stream (.github #45)
        body = self.body("edit")
        self.assertTrue(body.startswith("**Failed runs so far: 2.**"), body[:80])
        self.assertLess(body.index("## Why it failed"), body.index("Run: " + RUN_URL))
        self.assertIn("2 incomplete tasks (9/11 completed)", body.split("Run: ")[0])
        self.assertTrue(body.endswith("<!-- openspec-archive-failed-runs: 2 -->"))
        self.assertEqual(self.tail_block(lines)[-2], "Issue: https://github.com/Frazzled-Productions/example/issues/7")

    def test_a_later_failure_counts_on_from_the_marker(self):
        issues = json.dumps([{"number": 7, "title": "OpenSpec archive failed: add-x"}])
        self.env["FAKE_GH_ISSUE_BODY"] = "**Failed runs so far: 2.** old\n\n<!-- openspec-archive-failed-runs: 2 -->"
        self.report("add-x", "Could not push.", "PROBLEM: push refused\n", issues)
        body = self.body("edit")
        self.assertTrue(body.startswith("**Failed runs so far: 3.**"), body[:80])
        self.assertTrue(body.endswith("<!-- openspec-archive-failed-runs: 3 -->"))
        self.assertNotIn(" old", body)  # the body is replaced, not appended to

    def test_the_issue_cannot_be_edited(self):
        issues = json.dumps([{"number": 7, "title": "OpenSpec archive failed: add-x"}])
        self.env["FAKE_GH_FAIL"] = "issue edit"
        block = self.tail_block(self.report("add-x", "Could not push.", "PROBLEM: push refused\n", issues))
        self.assertEqual(block[-1], NOTE)
        self.assertIn("Could not open or update the issue", block[-2])

    def test_a_new_issue_starts_the_count(self):
        self.report("add-x", "Could not push.", "PROBLEM: push refused\n")
        self.assertTrue(self.body("create").endswith("<!-- openspec-archive-failed-runs: 1 -->"))

    def test_no_problem_lines_gives_the_last_20_lines(self):
        log = "".join(f"line {n}\n" for n in range(1, 31)) + "HTTP 403: GitHub Actions is not permitted to create pull requests\n"
        lines = self.report("add-x", "Could not open the archive PR.", log)
        block = self.tail_block(lines)
        errors = [line for line in block if line.startswith("::error::") and "%0A" in line]
        self.assertEqual(len(errors), 1)
        shown = errors[0][len("::error::"):].split("%0A")
        self.assertEqual(len(shown), 20)
        self.assertEqual(shown[0], "line 12")
        self.assertEqual(shown[-1], "HTTP 403: GitHub Actions is not permitted to create pull requests")
        self.assertIn("HTTP 403", self.body("create").split("Run: ")[0])

    def test_stuck_check_ends_with_the_checks(self):
        log = "Engine and app tests / Engine and app tests\tcompleted\tfailure\nTest integrity / Test integrity\tcompleted\tsuccess\n"
        lines = self.report("#42", "The archive PR #42 has been open for 31 minutes without merging.", log)
        block = "\n".join(self.tail_block(lines))
        self.assertIn("Engine and app tests / Engine and app tests\tcompleted\tfailure", block)

    def test_log_text_cannot_issue_workflow_commands(self):
        log = "PROBLEM: bad spec\n::add-mask::secret\n::warning::injected\n%0A::error::also\n"
        block = self.tail_block(self.report("add-x", "Archiving or the checks failed (output below).", log))
        commands = [line for line in block if line.startswith("::")]
        self.assertTrue(all(line.startswith("::error") for line in commands), commands)
        self.assertEqual(len(commands), 2)  # the reason and the one PROBLEM block
        self.assertIn("%250A::error::also", commands[1])  # a literal %0A stays text

    def test_issue_cannot_be_opened(self):
        self.env["FAKE_GH_FAIL"] = "issue create"
        block = self.tail_block(self.report("add-x", "Could not push.", "PROBLEM: push refused\n"))
        self.assertEqual(block[-1], NOTE)
        self.assertIn("Could not open or update the issue", block[-2])
        self.assertTrue(any("PROBLEM: push refused" in line for line in block))

    def test_each_problem_block_ends_at_the_next_command(self):
        log = ("PROBLEM: first thing\n  detail one\n$ openspec validate --specs\nTotals: 1 passed\n"
               "PROBLEM: second thing\n  detail two\n")
        block = self.tail_block(self.report("add-x", "Archiving or the checks failed (output below).", log))
        problems = [line for line in block if line.startswith("::error::PROBLEM: ")]
        self.assertEqual(problems, ["::error::PROBLEM: first thing%0A  detail one",
                                    "::error::PROBLEM: second thing%0A  detail two"])

    def test_at_most_ten_annotations(self):
        log = "".join(f"PROBLEM: thing {n}\n" for n in range(15))
        block = self.tail_block(self.report("add-x", "Archiving or the checks failed (output below).", log))
        self.assertEqual(len([line for line in block if line.startswith("::error")]), 10)  # GitHub shows 10 a step

    def test_a_long_problem_is_cut_short(self):
        log = "PROBLEM: long\n" + "".join(f"  line {n}\n" for n in range(200))
        block = self.tail_block(self.report("add-x", "Archiving or the checks failed (output below).", log))
        problem = next(line for line in block if line.startswith("::error::PROBLEM: long"))
        self.assertIn("cut short", problem)
        self.assertLess(problem.count("%0A"), 70)

    def test_the_issue_body_fits_githubs_limit(self):
        log = "x" * 120 + "\n"
        log = log * 1000 + "".join(f"PROBLEM: big {n}\n" + ("y" * 120 + "\n") * 40 for n in range(9))
        self.report("add-x", "Archiving or the checks failed (output below).", log)
        body = self.body("create")
        self.assertLessEqual(len(body), 65536)
        self.assertIn("PROBLEM: big 8", body.split("Run: ")[0])

    def test_the_link_is_the_last_line_gh_prints(self):
        self.env["FAKE_GH_CHATTER"] = "Creating issue in Frazzled-Productions/example"
        block = self.tail_block(self.report("add-x", "Could not push.", "PROBLEM: push refused\n"))
        self.assertEqual(block[-2], "Issue: " + fakegh.ISSUE_URL)

    def test_the_reason_survives_a_broken_helper(self):
        bad = self.dir / "badpy"
        bad.mkdir()
        (bad / "python3").write_text("#!/bin/sh\nexit 1\n")
        (bad / "python3").chmod(0o755)
        self.env["PATH"] = f"{bad}{os.pathsep}{self.env['PATH']}"
        block = self.tail_block(self.report("add-x", "Could not push\r\nto 100% of main.", "PROBLEM: push refused\n"))
        self.assertIn("::error::Could not push%0D%0Ato 100%25 of main.", block)
        self.assertEqual(block[-1], NOTE)

    def test_report_failure_uses_a_custom_log_without_exiting(self):
        (self.dir / "global.log").write_text("PROBLEM: unrelated global error\n", encoding="utf-8")
        (self.dir / "change.log").write_text("PROBLEM: change-specific error\n", encoding="utf-8")
        script = ('set +e -uo pipefail; source "$1"; cat "$2" >> "$LOG"; '
                  'report_failure "add-x" "Archiving or the checks failed (output below)." "$3"; echo "CONTINUED"')
        proc = subprocess.run(
            ["bash", "-c", script, "bash", str(REPORTER), str(self.dir / "global.log"), str(self.dir / "change.log")],
            env=self.env, capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("CONTINUED", proc.stdout)
        body = self.body("create")
        self.assertIn("change-specific error", body)
        self.assertNotIn("unrelated global error", body)


if __name__ == "__main__":
    unittest.main()
