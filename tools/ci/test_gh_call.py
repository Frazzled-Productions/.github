"""Tests for gh_call.py. Run: python3 -m unittest discover -s tools/ci -p 'test_*.py'"""
import io
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gh_call  # noqa: E402


class FakeGh:
    """Answers each call with the next (returncode, stdout, stderr) in turn."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, argv, capture_output, text):
        self.calls.append(argv)
        code, out, err = self.answers.pop(0)
        return subprocess.CompletedProcess(argv, code, out, err)


def go(fake, **kw):
    sleeps = []
    log = io.StringIO()
    try:
        out = gh_call.run_gh(["api", "repos/o/r/pulls/1"], runner=fake, sleep=sleeps.append, log=log, **kw)
    except gh_call.GhError as e:
        return ("error", str(e)), sleeps, log.getvalue()
    return ("ok", out), sleeps, log.getvalue()


class RunGh(unittest.TestCase):
    def test_success_first_time(self):
        fake = FakeGh((0, '{"n": 1}', ""))
        (kind, out), sleeps, _ = go(fake)
        self.assertEqual((kind, out), ("ok", '{"n": 1}'))
        self.assertEqual(sleeps, [])
        self.assertEqual(fake.calls, [["gh", "api", "repos/o/r/pulls/1"]])

    def test_transient_failure_is_retried_and_logged(self):
        fake = FakeGh((1, "", "HTTP 502: Bad Gateway"), (0, "ok", ""))
        (kind, out), sleeps, log = go(fake)
        self.assertEqual((kind, out), ("ok", "ok"))
        self.assertEqual(sleeps, [5])
        self.assertIn("HTTP 502: Bad Gateway", log)
        self.assertEqual(len(fake.calls), 2)

    def test_not_found_is_final_and_shows_gh_stderr(self):
        fake = FakeGh((1, "", "gh: Not Found (HTTP 404)"))
        (kind, msg), sleeps, _ = go(fake)
        self.assertEqual(kind, "error")
        self.assertIn("Not Found (HTTP 404)", msg)
        self.assertIn("exit 1", msg)
        self.assertEqual(sleeps, [])
        self.assertEqual(len(fake.calls), 1)

    def test_rate_limit_is_retried(self):
        fake = FakeGh((1, "", "HTTP 429: too many requests"), (0, "ok", ""))
        (kind, _), sleeps, _ = go(fake)
        self.assertEqual(kind, "ok")
        self.assertEqual(sleeps, [5])

    def test_gives_up_after_the_retries_with_the_last_error(self):
        fake = FakeGh((1, "", "timeout"), (1, "", "timeout"), (1, "", "GraphQL: something went wrong"))
        (kind, msg), sleeps, _ = go(fake)
        self.assertEqual(kind, "error")
        self.assertIn("GraphQL: something went wrong", msg)
        self.assertEqual(sleeps, [5, 10])
        self.assertEqual(len(fake.calls), 3)

    def test_no_output_still_says_so(self):
        fake = FakeGh((4, "", ""))
        (kind, msg), _, _ = go(fake, retries=0)
        self.assertEqual(kind, "error")
        self.assertIn("exit 4", msg)
        self.assertIn("no output", msg)


if __name__ == "__main__":
    unittest.main()
