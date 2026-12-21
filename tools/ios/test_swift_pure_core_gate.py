"""Tests for tools/ios/swift_pure_core_gate.py.

Run: python3 -m unittest discover -s tools/ios -p 'test_*.py'
Uses a stub `swift` executable and a deterministic clock; never requires a Swift toolchain.
"""
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import swift_pure_core_gate as gate  # noqa: E402


class FakeClock:
    def __init__(self, steps):
        self._iter = iter(steps)

    def __call__(self):
        return next(self._iter)


def make_stub_swift(bin_dir, log_file, version="Swift version 6.2.1 (swift-6.2.1-RELEASE)", fail_on=None):
    script = bin_dir / "swift"
    script.write_text(
        "#!/usr/bin/env bash\n"
        f'echo "$*" >> "{log_file}"\n'
        'if [ "${1:-}" = "--version" ]; then\n'
        f'  echo "{version}"\n'
        "  exit 0\n"
        "fi\n"
        + (f'if echo "$*" | grep -Fq -- "{fail_on}"; then exit 1; fi\n' if fail_on else "")
        + "exit 0\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


class PureCoreGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.pkg = self.root / "DemoEngine"
        self.pkg.mkdir()
        (self.pkg / "Package.swift").write_text("// swift-tools-version: 6.2\n", encoding="utf-8")
        (self.pkg / "Package.resolved").write_text('{"pins":[]}\n', encoding="utf-8")
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        self.log = self.root / "swift.log"
        self.out_file = self.root / "gh_output.txt"
        self.summary_file = self.root / "gh_summary.md"

    def tearDown(self):
        self.tmp.cleanup()

    def run_gate(self, extra_argv, clock_steps, env_extra=None):
        env = {
            **os.environ,
            "PATH": f"{self.bin_dir}{os.pathsep}{os.environ['PATH']}",
            "GITHUB_OUTPUT": str(self.out_file),
            "GITHUB_STEP_SUMMARY": str(self.summary_file),
            "GITHUB_REPOSITORY": "Frazzled-Productions/demo",
            "RUNNER_ENVIRONMENT": "self-hosted",
        }
        if env_extra:
            env.update(env_extra)
        with mock.patch.dict(os.environ, env, clear=True):
            return gate.main(
                ["--package-path", str(self.pkg), "--cache-root", str(self.root / "cache"), *extra_argv],
                clock=FakeClock(clock_steps),
            )

    def test_build_test_and_invariant_pass_within_budget(self):
        make_stub_swift(self.bin_dir, self.log)
        rc = self.run_gate(
            ["--extra-args=-c release", "--max-test-seconds", "60", "--invariant-filter", "InvariantTests", "--invariant-max-seconds", "30"],
            # build: 12s, test: 8.5s, invariants: 4.2s
            [0.0, 12.0, 12.0, 20.5, 20.5, 24.7],
        )
        self.assertEqual(rc, 0)
        calls = self.log.read_text(encoding="utf-8").splitlines()
        self.assertIn("build --package-path", calls[1])
        self.assertIn("--build-tests", calls[1])
        self.assertIn("test --package-path", calls[2])
        self.assertIn("--skip-build", calls[2])
        self.assertIn("--parallel", calls[2])
        for call in calls[1:]:
            self.assertIn("-c release", call)
        self.assertIn("--skip InvariantTests", calls[2])
        self.assertIn("--filter InvariantTests", calls[3])

        outputs = dict(line.split("=", 1) for line in self.out_file.read_text(encoding="utf-8").splitlines())
        self.assertEqual(outputs["build-seconds"], "12.00")
        self.assertEqual(outputs["test-seconds"], "8.50")
        self.assertEqual(outputs["invariant-seconds"], "4.20")
        self.assertIn("All pure-core checks passed", self.summary_file.read_text(encoding="utf-8"))

    def test_exceeding_max_test_seconds_fails_in_strict_mode_and_warns_otherwise(self):
        make_stub_swift(self.bin_dir, self.log)
        rc_strict = self.run_gate(["--max-test-seconds", "60", "--strict-timing", "true"], [0.0, 5.0, 5.0, 72.5])
        self.assertEqual(rc_strict, 1)

        rc_warn = self.run_gate(["--max-test-seconds", "60", "--strict-timing", "false"], [0.0, 5.0, 5.0, 72.5])
        self.assertEqual(rc_warn, 0)

    def test_invariant_budget_breach_fails_strict_mode(self):
        make_stub_swift(self.bin_dir, self.log)
        rc = self.run_gate(
            ["--max-test-seconds", "60", "--invariant-filter", "PropertyTests", "--invariant-max-seconds", "10"],
            [0.0, 4.0, 4.0, 9.0, 9.0, 25.0],
        )
        self.assertEqual(rc, 1)

    def test_test_failure_returns_nonzero(self):
        make_stub_swift(self.bin_dir, self.log, fail_on="--skip-build")
        rc = self.run_gate([], [0.0, 3.0, 3.0, 4.0])
        self.assertEqual(rc, 1)

    def test_persistent_cache_isolates_when_package_resolved_changes(self):
        make_stub_swift(self.bin_dir, self.log)
        self.assertEqual(self.run_gate([], [0.0, 1.0, 1.0, 2.0]), 0)
        cache_dirs = list((self.root / "cache").rglob("swift-6.2.1*"))
        self.assertEqual(len(cache_dirs), 1)
        marker = cache_dirs[0] / "stale.o"
        marker.write_text("old", encoding="utf-8")

        # Unchanged lockfile keeps marker.
        self.assertEqual(self.run_gate([], [0.0, 1.0, 1.0, 2.0]), 0)
        self.assertTrue(marker.exists())

        # Changed lockfile leaves the other PR warm.
        (self.pkg / "Package.resolved").write_text('{"pins":[{"identity":"x"}]}\n', encoding="utf-8")
        self.assertEqual(self.run_gate([], [0.0, 1.0, 1.0, 2.0]), 0)
        self.assertTrue(marker.exists())
        self.assertEqual(len(list((self.root / "cache").rglob("swift-6.2.1*"))), 2)

    def test_package_lock_held_through_build_and_test(self):
        make_stub_swift(self.bin_dir, self.log)

        def check_lock(cmd, clock):
            lock = next((self.root / "cache").rglob(".lock"))
            with lock.open("a") as handle, self.assertRaises(BlockingIOError):
                gate.fcntl.flock(handle, gate.fcntl.LOCK_EX | gate.fcntl.LOCK_NB)
            return 0, 1

        with mock.patch.object(gate, "run_timed", side_effect=check_lock) as timed:
            self.assertEqual(self.run_gate([], []), 0)
            self.assertEqual(timed.call_count, 2)

    def test_github_hosted_runner_skips_local_scratch_path(self):
        make_stub_swift(self.bin_dir, self.log)
        rc = self.run_gate([], [0.0, 1.0, 1.0, 2.0], env_extra={"RUNNER_ENVIRONMENT": "github-hosted"})
        self.assertEqual(rc, 0)
        self.assertNotIn("--scratch-path", self.log.read_text(encoding="utf-8"))

    def test_unsafe_extra_args_are_rejected(self):
        make_stub_swift(self.bin_dir, self.log)
        rc = self.run_gate(["--extra-args", "--verbose; rm -rf /"], [0.0, 1.0])
        self.assertEqual(rc, 2)

    def test_missing_package_swift_fails(self):
        make_stub_swift(self.bin_dir, self.log)
        empty = self.root / "MissingPkg"
        empty.mkdir()
        with mock.patch.dict(os.environ, {"PATH": f"{self.bin_dir}{os.pathsep}{os.environ['PATH']}"}):
            rc = gate.main(["--package-path", str(empty)])
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
