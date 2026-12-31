"""Shape checks on the shared workflows that a lint does not make. Run: python3 -m unittest discover -s tools/ci -p 'test_*.py'

A required check's job must never carry an `if:` (a skipped job counts as passing a required check),
and every OpenSpec workflow installs the one pinned binary through tools/ci/openspec-install.sh, on
every runner, with no npm or Node step (ops #363). `install-openspec` stays accepted and does nothing.
"""
import pathlib
import re
import unittest

WORKFLOWS = pathlib.Path(__file__).resolve().parents[2] / ".github/workflows"


class Shape(unittest.TestCase):
    def test_required_check_jobs_have_no_if(self):
        for name in ("openspec-required.yml", "context-budget.yml"):
            text = (WORKFLOWS / name).read_text(encoding="utf-8")
            jobs = text.split("\njobs:\n", 1)[1]
            self.assertIsNone(re.search(r"^    if:", jobs, re.M), name)

    def test_openspec_install_is_the_pinned_script_on_every_runner(self):
        fetch = "      - name: Fetch the shared OpenSpec tools at this workflow's commit\n"
        step = (
            "      - name: Install the pinned openspec CLI\n"
            '        run: bash "$RUNNER_TEMP/frazzled-openspec-tools/tools/ci/openspec-install.sh" "$RUNNER_TEMP/openspec-bin"\n'
            "\n"
            "      - name: Show the openspec CLI on PATH\n"
            "        run: command -v openspec\n"
        )
        for name in ("openspec-archive.yml", "openspec-overlap.yml", "openspec-docs-check.yml"):
            text = (WORKFLOWS / name).read_text(encoding="utf-8")
            self.assertEqual(text.count(step), 1, name)
            self.assertNotIn("continue-on-error", text, name)
            self.assertLess(text.index(fetch), text.index(step), name)
            self.assertLess(text.index(step), text.index("uses: actions/checkout@"), name)
            first_use = re.search(r"^\s+(?:run: )?(?:openspec (?:validate|archive)|python3 .*archive\.py)", text, re.M)
            if first_use:
                self.assertLess(text.index(step), first_use.start(), name)
            self.assertRegex(text, r"install-openspec:\n(?:        .*\n)*?        default: false\n", name)

    def test_no_npm_node_or_second_pin_for_openspec(self):
        for name in ("openspec-archive.yml", "openspec-overlap.yml", "openspec-docs-check.yml"):
            self.assertNotIn("setup-node", (WORKFLOWS / name).read_text(encoding="utf-8"), name)
        for path in WORKFLOWS.glob("*.yml"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("@fission-ai/openspec", text, path.name)
            if path.name != "self-test.yml":  # Its pin check reads the release's SHA256SUMS.
                self.assertNotIn("Fission-AI/OpenSpec", text, path.name)
            self.assertNotIn("if: inputs.install-openspec", text, path.name)


    def test_simulated_archive_never_hides_the_overlap_step(self):
        # A change stuck on main makes "Simulated archive" red on every PR (ops #227); the overlap
        # report must still run, so the simulate step comes after it and runs unless cancelled.
        text = (WORKFLOWS / "openspec-overlap.yml").read_text(encoding="utf-8")
        names = re.findall(r"^      - name: (.*)$", text, re.M)
        self.assertEqual(names[-1], "Simulated archive", names)
        self.assertIn("      - name: Simulated archive\n        if: ${{ !cancelled() }}\n", text)

    def test_composite_actions_pin_uses_and_avoid_input_injection(self):
        actions_root = WORKFLOWS.parents[1] / "actions"
        action_files = sorted(actions_root.glob("*/action.yml"))
        self.assertGreaterEqual(len(action_files), 3)
        for path in action_files:
            text = path.read_text(encoding="utf-8")
            for m in re.finditer(r"^\s*uses:\s*([^\s#]+)", text, re.M):
                ref = m.group(1)
                self.assertRegex(ref, r"@[0-9a-f]{40}$", f"{path}: unpinned action {ref}")
            # Composite steps must pass inputs via env:, never interpolate ${{ inputs.* }} inside run:.
            for m in re.finditer(r"run:\s*\|\n((?:        .*\n|\n)*)", text):
                self.assertNotIn("${{ inputs.", m.group(1), f"{path}: direct inputs interpolation in run:")

    def test_visual_evidence_workflow_uses_light_route_and_pins_upload_artifact(self):
        text = (WORKFLOWS / "visual-evidence.yml").read_text(encoding="utf-8")
        self.assertIn("vars.LIGHT_RUNNER", text)
        self.assertRegex(text, r"actions/upload-artifact@[0-9a-f]{40}")
        self.assertNotIn("xcodebuild", text)

    def test_code_quality_workflows_pin_actions_permissions_and_runners(self):
        for name in ("swiftlint.yml", "swiftformat.yml", "periphery.yml", "knip.yml"):
            text = (WORKFLOWS / name).read_text(encoding="utf-8")
            self.assertIn("workflow_call:", text, name)
            self.assertIn("permissions:\n  contents: read\n", text, name)
            jobs = text.split("\njobs:\n", 1)[1]
            self.assertIsNone(re.search(r"^    if:", jobs, re.M), name)
            for m in re.finditer(r"^\s*-?\s*uses:\s*([^\s#]+)", jobs, re.M):
                ref = m.group(1)
                self.assertRegex(ref, r"@[0-9a-f]{40}$", f"{name}: unpinned action {ref}")
            self.assertIn("persist-credentials: false", text, name)
            for m in re.finditer(r"run:\s*\|\n((?:          .*\n|\n)*)", jobs):
                self.assertNotIn("${{ inputs.", m.group(1), f"{name}: direct inputs interpolation in run:")

        for name in ("swiftlint.yml", "swiftformat.yml", "knip.yml"):
            text = (WORKFLOWS / name).read_text(encoding="utf-8")
            self.assertIn("vars.LIGHT_RUNNER", text, name)

        swiftlint = (WORKFLOWS / "swiftlint.yml").read_text(encoding="utf-8")
        self.assertIn("mktemp ./.swiftlint-frazzled-default.XXXXXX", swiftlint)
        self.assertIn("trap cleanup EXIT", swiftlint)
        self.assertIn("--config .swiftlint-default.tmp.yml --config .swiftlint.yml", swiftlint)

        periphery = (WORKFLOWS / "periphery.yml").read_text(encoding="utf-8")
        self.assertIn('["self-hosted", "macOS", "ARM64"]', periphery)
        self.assertIn("with-build-lock.sh", periphery)
        self.assertIn("--baseline", periphery)

        knip = (WORKFLOWS / "knip.yml").read_text(encoding="utf-8")
        self.assertIn("default: ''", knip)
        self.assertIn("actions/setup-node@", knip)

    def test_non_xcode_reusable_workflows_default_to_light_runner(self):
        # Every non-Xcode reusable workflow must default to vars.LIGHT_RUNNER (so private callers
        # land on the self-hosted hexos pool instead of burning GitHub-hosted minutes) and fall
        # back to ubuntu-latest for public callers.
        xcode_workflows = {"ios-ci.yml", "ios-testflight.yml", "periphery.yml"}
        checked = []
        for path in sorted(WORKFLOWS.glob("*.yml")):
            text = path.read_text(encoding="utf-8")
            if "workflow_call:" not in text or path.name in xcode_workflows:
                continue
            checked.append(path.name)
            jobs = text.split("\njobs:\n", 1)[1]
            runs_on_lines = re.findall(r"^\s+runs-on:\s*(.+)$", jobs, re.M)
            self.assertTrue(runs_on_lines, f"{path.name}: no runs-on lines found")
            for expr in runs_on_lines:
                self.assertIn("vars.LIGHT_RUNNER", expr, f"{path.name}: job runs-on {expr!r} bypasses vars.LIGHT_RUNNER")
            self.assertRegex(
                text,
                r"      runs-on:\n(?:        .*\n)*?        default: ''\n",
                f"{path.name}: runs-on input must default to ''",
            )
        self.assertGreaterEqual(len(checked), 20)

    def test_swiftlint_default_config_blocks_core_hazards_and_allows_local_layering(self):
        cfg = (WORKFLOWS.parents[1] / "tools/ci/swiftlint-default.yml").read_text(encoding="utf-8")
        self.assertNotIn("only_rules:", cfg)
        for token in (
            "force_unwrapping",
            "force_cast",
            "force_try",
            "function_body_length",
            "type_body_length",
            "file_length",
            "swallowed_try_optional",
            "empty_catch_block",
        ):
            self.assertIn(token, cfg)


if __name__ == "__main__":
    unittest.main()
