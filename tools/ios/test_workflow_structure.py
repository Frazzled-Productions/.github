"""Structure of the shared iOS workflows (ops #345, light-runner-shared-ci design D1 and D5).

Run: python3 -m unittest discover -s tools/ios -p 'test_*.py' (needs PyYAML, which the hosted Ubuntu
runner's python3 has).

The script tests stub Xcode, so nothing else notices when a workflow edit moves an Xcode job to the
light route, drops the `if: always()` from the reap after, or takes a build out of the host build
lock (all three slipped through the 28 October 2026 final review with every self-test green). This
reads ios-ci.yml and ios-testflight.yml and checks:
  - the Xcode jobs run on the caller's runner, by default ["self-hosted", "macOS", "ARM64"];
  - a reap runs before the first Xcode step, and an `if: always()` reap after the last;
  - every command in a step that runs xcodebuild, swift test, the lockfile check or the release
    (archive) script runs it through with-build-lock.sh (comment lines are ignored);
  - each locked step's timeout is below the job's and at least 60 (the lock wait) plus its work;
  - the Lockfile gate job is light.
Each check is also proven against a mutated copy, so a check that stops looking fails here.
"""
import copy
import json
import pathlib
import re
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"

XCODE_RUNNER = ["self-hosted", "macOS", "ARM64"]
CALLER_RUNNER = "${{ fromJSON(inputs.runs-on) }}"
LIGHT_RUNNER = "${{ fromJSON(vars.LIGHT_RUNNER || '\"ubuntu-latest\"') }}"
LOCK_WAIT = 60
# Minutes of real work in each locked step beyond the lock wait (design D5: 90, 75 and 120 minutes).
XCODE_JOBS = {
    ("ios-ci.yml", "test"): 30,
    ("ios-ci.yml", "lockfile"): 15,
    ("ios-testflight.yml", "upload"): 60,
}
LIGHT_JOBS = {("ios-ci.yml", "lockfile-gate")}
LIGHT_FLEX_RUNNER = (
    "${{ inputs.runs-on == '' && fromJSON(vars.LIGHT_RUNNER || '\"ubuntu-latest\"') "
    "|| (startsWith(inputs.runs-on, '[') || startsWith(inputs.runs-on, '\"')) "
    "&& fromJSON(inputs.runs-on) || inputs.runs-on }}"
)
FAST_SWIFT_JOBS = {("swift-pure-core-gate.yml", "pure-core")}
XCODE_WORK = re.compile(r"xcodebuild|swift test|lockfile-check\.sh|RELEASE_SCRIPT")
# A command runs through the wrapper when the wrapper is what it starts (`bash ".../with-build-lock.sh"
# ... -- <work>`), so a second Xcode command after it, or a comment naming it, does not count.
LOCKED = re.compile(r"\s*(bash\s+)?\"?[^\s\"]*with-build-lock\.sh\"?\s")
REAP = re.compile(r"ci-sim\.sh\"? reap")


def load(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def inputs_of(wf):
    # PyYAML reads the `on` key as True.
    on = wf.get("on", wf.get(True)) or {}
    return (on.get("workflow_call") or {}).get("inputs") or {}


def minutes(value, inputs):
    if isinstance(value, int):
        return value
    m = re.fullmatch(r"\$\{\{\s*inputs\.([\w-]+)\s*\}\}", str(value).strip())
    return int(inputs[m.group(1)]["default"]) if m else None


def commands(run):
    """The shell commands in a step's `run`, one string each: comment lines dropped, a line ending in
    a backslash or inside an open single-quoted argument (a `bash -c '...'` body) joined to the next."""
    out, cur = [], ""
    for line in run.splitlines():
        if not cur and (not line.strip() or line.strip().startswith("#")):
            continue
        cur += line + "\n"
        if cur.count("'") % 2 == 0 and not line.rstrip().endswith("\\"):
            out.append(cur)
            cur = ""
    if cur:
        out.append(cur)
    return out


def violations(name, wf):
    """Every structure rule `wf` (the parsed workflow called `name`) breaks."""
    out = []
    inputs = inputs_of(wf)
    jobs = wf.get("jobs") or {}
    for (wf_name, job_id), work in XCODE_JOBS.items():
        if wf_name != name:
            continue
        job = jobs.get(job_id)
        if job is None:
            out.append(f"{name} {job_id}: missing")
            continue
        where = f"{name} {job_id}"
        if job.get("runs-on") != CALLER_RUNNER:
            out.append(f"{where}: runs-on is {job.get('runs-on')!r}, not the caller's Xcode runner")
        else:
            default = (inputs.get("runs-on") or {}).get("default")
            if json.loads(default or "null") != XCODE_RUNNER:
                out.append(f"{where}: runs-on input defaults to {default!r}, not {XCODE_RUNNER}")
        steps = job.get("steps") or []
        runs = [str(s.get("run") or "") for s in steps]
        xcode = [i for i, r in enumerate(runs) if XCODE_WORK.search(r)]
        reaps = [i for i, r in enumerate(runs) if REAP.search(r)]
        if not xcode:
            out.append(f"{where}: no Xcode step found")
            continue
        if not any(i < xcode[0] and "if" not in steps[i] for i in reaps):
            out.append(f"{where}: no reap before the first Xcode step")
        if not any(i > xcode[-1] and str(steps[i].get("if", "")).strip() == "always()" for i in reaps):
            out.append(f"{where}: no `if: always()` reap after the last Xcode step")
        job_timeout = minutes(job.get("timeout-minutes"), inputs)
        for i in xcode:
            step = steps[i]
            label = f"{where} step {step.get('name', i)!r}"
            if any(XCODE_WORK.search(c) and not LOCKED.match(c) for c in commands(runs[i])):
                out.append(f"{label}: runs Xcode work outside with-build-lock.sh")
            step_timeout = minutes(step.get("timeout-minutes"), inputs)
            if step_timeout is None or job_timeout is None:
                out.append(f"{label}: step or job has no timeout")
                continue
            if step_timeout >= job_timeout:
                out.append(f"{label}: step timeout {step_timeout} is not below the job's {job_timeout}")
            if step_timeout < LOCK_WAIT + work:
                out.append(f"{label}: step timeout {step_timeout} is under {LOCK_WAIT} (lock wait) + {work} (work)")
    for wf_name, job_id in LIGHT_JOBS:
        if wf_name == name:
            job = jobs.get(job_id) or {}
            if job.get("runs-on") != LIGHT_RUNNER:
                out.append(f"{name} {job_id}: runs-on is {job.get('runs-on')!r}, not the light route")
    if name == "ios-ci.yml":
        test_runs = "\n".join(str(s.get("run") or "") for s in (jobs.get("test") or {}).get("steps") or [])
        if "prepare-xcode-cache.sh" not in test_runs:
            out.append("ios-ci.yml test: does not prepare persistent caches via prepare-xcode-cache.sh")
    for wf_name, job_id in FAST_SWIFT_JOBS:
        if wf_name != name:
            continue
        job = jobs.get(job_id)
        if job is None:
            out.append(f"{name} {job_id}: missing")
            continue
        if job.get("runs-on") != LIGHT_FLEX_RUNNER:
            out.append(f"{name} {job_id}: runs-on is {job.get('runs-on')!r}, not the light route")
        if (inputs.get("runs-on") or {}).get("default") != "":
            out.append(f"{name} {job_id}: runs-on input must default to '' (never the Mac Xcode runner)")
        all_runs = "\n".join(str(s.get("run") or "") for s in (job.get("steps") or []))
        if "xcodebuild" in all_runs or "with-build-lock.sh" in all_runs:
            out.append(f"{name} {job_id}: fast pure-core gate must not run xcodebuild or take the Xcode build lock")
    return out


def step_index(job, pattern, **match):
    for i, s in enumerate(job["steps"]):
        if re.search(pattern, str(s.get("run") or "")) and all(s.get(k) == v for k, v in match.items()):
            return i
    raise AssertionError(f"no step matching {pattern!r} {match}")


class RealWorkflows(unittest.TestCase):
    def test_ios_ci(self):
        self.assertEqual(violations("ios-ci.yml", load("ios-ci.yml")), [])

    def test_ios_testflight(self):
        self.assertEqual(violations("ios-testflight.yml", load("ios-testflight.yml")), [])

    def test_swift_pure_core_gate(self):
        self.assertEqual(violations("swift-pure-core-gate.yml", load("swift-pure-core-gate.yml")), [])


class Mutations(unittest.TestCase):
    """Each check catches the edit it exists for."""

    def setUp(self):
        self.ci = copy.deepcopy(load("ios-ci.yml"))
        self.tf = copy.deepcopy(load("ios-testflight.yml"))
        self.pure = copy.deepcopy(load("swift-pure-core-gate.yml"))

    def assertCaught(self, name, wf, text):
        found = violations(name, wf)
        self.assertTrue(any(text in v for v in found), f"expected {text!r} in {found}")

    def test_lockfile_job_on_the_light_route(self):
        self.ci["jobs"]["lockfile"]["runs-on"] = LIGHT_RUNNER
        self.assertCaught("ios-ci.yml", self.ci, "lockfile: runs-on is")

    def test_xcode_default_runner_changed(self):
        self.ci[True]["workflow_call"]["inputs"]["runs-on"]["default"] = '["light"]'
        self.assertCaught("ios-ci.yml", self.ci, "runs-on input defaults to")

    def test_reap_after_without_always(self):
        job = self.ci["jobs"]["test"]
        del job["steps"][step_index(job, REAP.pattern, **{"if": "always()"})]["if"]
        self.assertCaught("ios-ci.yml", self.ci, "test: no `if: always()` reap after")

    def test_reap_before_removed(self):
        job = self.tf["jobs"]["upload"]
        del job["steps"][step_index(job, REAP.pattern)]
        self.assertCaught("ios-testflight.yml", self.tf, "upload: no reap before")

    def test_lock_wrapper_removed(self):
        job = self.ci["jobs"]["test"]
        step = job["steps"][step_index(job, "with-build-lock")]
        step["run"] = "swift test --package-path \"$ENGINE_PACKAGE\"\nxcodebuild test -project \"$PROJECT\"\n"
        self.assertCaught("ios-ci.yml", self.ci, "runs Xcode work outside with-build-lock.sh")

    def test_second_unlocked_xcode_line_in_a_locked_step(self):
        job = self.ci["jobs"]["test"]
        job["steps"][step_index(job, "with-build-lock")]["run"] += "\nxcodebuild test -project \"$PROJECT\" -scheme X\n"
        self.assertCaught("ios-ci.yml", self.ci, "runs Xcode work outside with-build-lock.sh")

    def test_wrapper_named_only_in_a_comment(self):
        job = self.ci["jobs"]["test"]
        step = job["steps"][step_index(job, "with-build-lock")]
        step["run"] = "# runs under with-build-lock.sh\n" + step["run"].replace("with-build-lock.sh", "nolock.sh")
        self.assertCaught("ios-ci.yml", self.ci, "runs Xcode work outside with-build-lock.sh")

    def test_archive_outside_the_lock(self):
        job = self.tf["jobs"]["upload"]
        job["steps"].insert(step_index(job, "with-build-lock"), {"name": "Archive", "run": 'zsh "$RELEASE_SCRIPT"',
                                                                 "timeout-minutes": 120})
        self.assertCaught("ios-testflight.yml", self.tf, "'Archive': runs Xcode work outside with-build-lock.sh")

    def test_step_timeout_not_below_the_job(self):
        job = self.ci["jobs"]["lockfile"]
        job["steps"][step_index(job, "with-build-lock")]["timeout-minutes"] = 85
        self.assertCaught("ios-ci.yml", self.ci, "is not below the job's 85")

    def test_step_timeout_leaves_no_room_for_work(self):
        job = self.tf["jobs"]["upload"]
        job["steps"][step_index(job, "with-build-lock")]["timeout-minutes"] = 90
        self.assertCaught("ios-testflight.yml", self.tf, "is under 60 (lock wait) + 60 (work)")

    def test_lockfile_gate_on_the_xcode_runner(self):
        self.ci["jobs"]["lockfile-gate"]["runs-on"] = CALLER_RUNNER
        self.assertCaught("ios-ci.yml", self.ci, "lockfile-gate: runs-on is")

    def test_ios_ci_drops_prepare_xcode_cache(self):
        job = self.ci["jobs"]["test"]
        step = job["steps"][step_index(job, "prepare-xcode-cache")]
        step["run"] = "echo dir= >> \"$GITHUB_OUTPUT\""
        self.assertCaught("ios-ci.yml", self.ci, "prepare-xcode-cache.sh")

    def test_pure_core_gate_moved_to_xcode_runner(self):
        self.pure["jobs"]["pure-core"]["runs-on"] = CALLER_RUNNER
        self.assertCaught("swift-pure-core-gate.yml", self.pure, "pure-core: runs-on is")

    def test_pure_core_gate_takes_xcode_build_lock(self):
        self.pure["jobs"]["pure-core"]["steps"].append({"name": "Bad", "run": "with-build-lock.sh -- xcodebuild test"})
        self.assertCaught("swift-pure-core-gate.yml", self.pure, "must not run xcodebuild or take the Xcode build lock")


if __name__ == "__main__":
    unittest.main()
