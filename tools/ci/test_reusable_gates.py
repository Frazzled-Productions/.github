"""Exercise the workflow scripts with synthetic build and HTTP fixtures."""

import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[2]


def script(name):
    workflow = (ROOT / ".github/workflows" / (name + ".yml")).read_text()
    return textwrap.dedent(workflow.rsplit("run: |\n", 1)[1])


class Warnings(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        (self.root / "frazzled-openspec-tools").symlink_to(ROOT)
        (self.root / "baseline").write_text("A.swift:3:4: warning: unused\n")

    def compare(self, log="", command="", baseline="baseline"):
        (self.root / "log").write_text(log)
        env = dict(os.environ, RUNNER_TEMP=str(self.root), LOG_ARTIFACT="",
                   LOG_FILE="" if command else "log", BASELINE=baseline, BUILD_COMMAND=command)
        return subprocess.run(["bash", "-c", script("swift-warning-ratchet")],
                              cwd=self.root, env=env, text=True, capture_output=True)

    def test_match_repeat_and_burn_down(self):
        log = f"{self.root}/A.swift:3:4: \033[33mwarning:\033[0m unused\n  | `- warning: unused\n"
        self.assertEqual(self.compare(log).returncode, 0)
        self.assertNotEqual(self.compare(log * 2).returncode, 0)
        result = self.compare("Build complete\n")
        self.assertEqual(result.returncode, 0)
        self.assertIn("1 removed", result.stdout)

    def test_snapshot_flag_is_a_filename(self):
        (self.root / "--snapshot").write_text("")
        result = self.compare("warning: unexpected\n", baseline="--snapshot")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("NEW warning: unexpected", result.stdout)

    def test_source_notes_and_baseline_comments(self):
        (self.root / "baseline").write_text("\n  # reviewed\n  \nA.swift:3:4: warning: unused\n")
        result = self.compare("""A.swift:3:4: warning: unused
3 | print("value: warning: not a diagnostic")
  |     `- warning: unused
4 │ warning: source
A.swift:4:1: note: warning: quoted
note: warning: quoted
""")
        self.assertEqual(result.returncode, 0)
        self.assertIn("1 total, 0 new, 0 removed", result.stdout)

    def test_replacement_and_failed_command(self):
        result = self.compare(command="echo 'B.swift:5: warning: unused' >&2")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("NEW B.swift:5:", result.stdout)
        self.assertEqual(self.compare(command="echo build; exit 7").returncode, 7)
        self.assertNotEqual(self.compare().returncode, 0)


class Smoke(unittest.TestCase):
    def check_routes(self, paths, origin="https://example.org"):
        code = script("web-deploy-smoke").split("<<'PY'\n")[1].rsplit("\nPY", 1)[0]
        fixture = """
import http.client
import time
time.sleep = lambda seconds: print("backoff", seconds)
attempts = {}
class Connection:
    def __init__(self, host, port, timeout):
        assert host == "example.org"
    def request(self, method, path, headers):
        assert method == "GET"
        assert headers["User-Agent"].strip()
        attempts[path] = attempts.get(path, 0) + 1
        if path == "/recover" and attempts[path] == 1:
            raise TimeoutError("temporary")
        self.status = {"/terms": 404, "/redirect": 301, "/down": 502}.get(path, 200)
        if path == "/recover" and attempts[path] == 2:
            self.status = 503
        self.path = path
    def getresponse(self):
        return self
    def getheader(self, key):
        return " " if self.path == "/privacy" and key == "Referrer-Policy" else "ok"
    def close(self):
        pass
http.client.HTTPSConnection = Connection
"""
        env = dict(os.environ, BASE_URL=origin, ROUTES=paths,
                   HEADERS="Content-Security-Policy\nReferrer-Policy")
        return subprocess.run(["python3", "-c", fixture + code], env=env,
                              text=True, capture_output=True)

    def test_retries_and_backoff(self):
        result = self.check_routes("/recover")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("backoff 1\nbackoff 2\nOK example.org/recover HTTP 200", result.stdout)
        result = self.check_routes("/down")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("HTTP 502 after 3 attempts", result.stdout)
        self.assertEqual(result.stdout.count("backoff"), 2)

    def test_invalid_ports(self):
        for port in ("bad", "65536", "0", ""):
            result = self.check_routes("/", "https://example.org:" + port)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("HTTPS origin", result.stderr)
            self.assertNotIn("Traceback", result.stderr)

    def test_all_failures_reported(self):
        self.assertEqual(self.check_routes("/").returncode, 0)
        result = self.check_routes("/\n/privacy\n/terms\n/redirect")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("backoff", result.stdout)
        for message in ("HTTP 404", "HTTP 301", "/privacy HTTP 200 missing Referrer-Policy"):
            self.assertIn(message, result.stdout)
        self.assertNotEqual(self.check_routes("//other.example").returncode, 0)
