"""Unit tests for tools/ci/sdlc_guards.py and .github/workflows/sdlc-guards.yml.

Run via: ~/.agents/bin/agent-pool test -- python3 -m unittest discover -s tools/ci -p 'test_sdlc_guards.py' -v
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

TOOLS_CI = pathlib.Path(__file__).resolve().parent
ROOT = TOOLS_CI.parents[1]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "sdlc-guards.yml"
DOC_PATH = ROOT / "docs" / "sdlc-guards.md"
SCRIPT_PATH = TOOLS_CI / "sdlc_guards.py"

sys.path.insert(0, str(TOOLS_CI))
import sdlc_guards  # noqa: E402


def make_diff(path: str, added: list[str], removed: list[str] | None = None, start_line: int = 1) -> str:
    """Build a minimal unified diff (-U0) for a single file."""
    removed = removed or []
    old_count = len(removed)
    new_count = len(added)
    lines = [
        f"diff --git a/{path} b/{path}",
        "--- /dev/null" if old_count == 0 else f"--- a/{path}",
        f"+++ b/{path}",
        f"@@ -{start_line},{old_count} +{start_line},{new_count} @@",
    ]
    lines.extend(f"-{line}" for line in removed)
    lines.extend(f"+{line}" for line in added)
    return "\n".join(lines) + "\n"


def _hex(value: str) -> str:
    return bytes.fromhex(value).decode("ascii")


# Synthetic vendor tokens decoded at test runtime so this test file remains provider-agnostic.
VENDOR_A = _hex("6f70656e6169")
VENDOR_B = _hex("616e7468726f706963")
VENDOR_C = _hex("636c61756465")
VENDOR_D = _hex("67656d696e69")
VENDOR_E = _hex("6770742d346f")
VENDOR_F = _hex("636f646578")


class OpenSpecOracleGuardTests(unittest.TestCase):
    def test_flags_proposal_without_oracle_or_test_task(self):
        diff = make_diff(
            "openspec/changes/fast-sync/proposal.md",
            [
                "# Fast sync",
                "",
                "## Motivation",
                "Make sync quicker for users.",
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["openspec-oracle"])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].rule, "openspec-oracle")
        self.assertIn("fast-sync", findings[0].message)

    def test_flags_empty_oracle_section(self):
        diff = make_diff(
            "openspec/changes/empty-oracle/proposal.md",
            [
                "# Empty oracle",
                "## Oracle",
                "<!-- TODO -->",
                "## Scope",
                "Something else.",
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["openspec-oracle"])
        self.assertEqual(len(findings), 1)

    def test_passes_with_oracle_section_and_content(self):
        diff = make_diff(
            "openspec/changes/good-change/proposal.md",
            [
                "# Good change",
                "## Oracle",
                "- `swift test --filter SyncInvariantTests` passes with zero collisions.",
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["openspec-oracle"])
        self.assertEqual(findings, [])

    def test_passes_with_explicit_regression_task_in_tasks_md(self):
        diff = make_diff(
            "openspec/changes/good-tasks/tasks.md",
            [
                "# Tasks",
                "- [ ] 1.1 Implement parser fix",
                "- [ ] 1.2 Add regression test covering malformed payloads",
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["openspec-oracle"])
        self.assertEqual(findings, [])

    def test_passes_when_tasks_modified_and_proposal_on_disk_has_oracle(self):
        diff = make_diff(
            "openspec/changes/existing-change/tasks.md",
            ["- [x] 1.1 Finished implementation"],
            removed=["- [ ] 1.1 Finished implementation"],
        )
        file_contents = {
            "openspec/changes/existing-change/proposal.md": "# Title\n\n## Oracle\nRun `pytest tests/test_sync.py`.\n",
            "openspec/changes/existing-change/tasks.md": "- [x] 1.1 Finished implementation\n",
        }
        findings = sdlc_guards.evaluate_diff(diff, rules=["openspec-oracle"], file_contents=file_contents)
        self.assertEqual(findings, [])

    def test_flags_vague_manual_task_only(self):
        diff = make_diff(
            "openspec/changes/vague/tasks.md",
            [
                "# Tasks",
                "- [ ] 1.1 Update settings screen",
                "- [ ] 1.2 Check manually that it looks fine",
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["openspec-oracle"])
        self.assertEqual(len(findings), 1)

    def test_ignores_archived_openspec_changes(self):
        diff = make_diff(
            "openspec/changes/archive/2026-10-01-old-change/proposal.md",
            ["# Old change", "No oracle here."],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["openspec-oracle"])
        self.assertEqual(findings, [])

    def test_respects_inline_escape_hatch(self):
        diff = make_diff(
            "openspec/changes/copy-only/proposal.md",
            [
                "# Copy tweak",
                "<!-- sdlc-guard-ignore: copy-only documentation update -->",
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["openspec-oracle"])
        self.assertEqual(findings, [])


class DisplayStringKeyGuardTests(unittest.TestCase):
    def test_flags_foreach_name_title_label(self):
        diff = make_diff(
            "App/Views/RoastListView.swift",
            [
                "ForEach(roasts, id: \\.name) { roast in",
                "ForEach(sections, id: \\.title) { section in",
                "ForEach(tags, id: \\.label) { tag in",
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["display-string-key"])
        self.assertEqual(len(findings), 3)
        self.assertTrue(all(f.rule == "display-string-key" for f in findings))

    def test_flags_multiline_foreach_id_keypath(self):
        diff = make_diff(
            "App/Views/PickerView.swift",
            [
                "ForEach(",
                "    items,",
                "    id: \\.displayName",
                ") { item in",
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["display-string-key"])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].line, 3)

    def test_flags_swift_charts_formatted_string_x_value(self):
        diff = make_diff(
            "App/Views/HourlyChart.swift",
            [
                'BarMark(x: .value("Hour", bucket.date.formatted(.dateTime.hour())), y: .value("Count", bucket.count))',
                'LineMark(x: .value("Time", formatter.string(from: point.date)), y: .value("Temp", point.temp))',
                'AreaMark(x: .value("Slot", "\\(slot.hour):00"), y: .value("Val", slot.value))',
                'PointMark(x: .value("Day", entry.hourLabel), y: .value("Score", entry.score))',
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["display-string-key"])
        self.assertEqual(len(findings), 4)

    def test_allows_stable_ids_and_date_or_numeric_chart_values(self):
        diff = make_diff(
            "App/Views/SafeChart.swift",
            [
                "ForEach(roasts, id: \\.id) { roast in",
                "ForEach(items) { item in",
                'BarMark(x: .value("Hour", bucket.date, unit: .hour), y: .value("Count", bucket.count))',
                'LineMark(x: .value("Elapsed", sample.elapsedSeconds), y: .value("Temp", sample.temp))',
                "// Comment mentioning ForEach(x, id: \\.name) should not trigger",
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["display-string-key"])
        self.assertEqual(findings, [])

    def test_escape_hatch_same_line_and_previous_line(self):
        diff = make_diff(
            "App/Views/StaticList.swift",
            [
                "ForEach(staticTabs, id: \\.title) { tab in // sdlc-guard-ignore: compile-time unique tabs",
                "// sdlc-guard-ignore[display-string-key]: fixed 7 weekday keys",
                'BarMark(x: .value("Day", day.dayLabel), y: .value("Total", day.total))',
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["display-string-key"])
        self.assertEqual(findings, [])


class HostileDecodeGuardTests(unittest.TestCase):
    def test_flags_swift_dictionary_unique_keys(self):
        diff = make_diff(
            "RoastEngine/Sources/Decoder.swift",
            [
                "let lookup = Dictionary(uniqueKeysWithValues: decoded.map { ($0.id, $0) })",
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["hostile-decode"])
        self.assertEqual(len(findings), 1)
        self.assertIn("uniqueKeysWithValues", findings[0].message)

    def test_allows_swift_dictionary_uniquing_keys_with(self):
        diff = make_diff(
            "RoastEngine/Sources/Decoder.swift",
            [
                "let lookup = Dictionary(decoded.map { ($0.id, $0) }, uniquingKeysWith: { _, latest in latest })",
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["hostile-decode"])
        self.assertEqual(findings, [])

    def test_flags_swift_unguarded_int_from_double(self):
        diff = make_diff(
            "RoastEngine/Sources/Metrics.swift",
            [
                "let epoch = Int(date.timeIntervalSince1970)",
                "let pct = Int((ratio * 100.0).rounded())",
                "let mins = Int(floor(duration / 60))",
                "let whole = Int(Double(raw) * 1.5)",
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["hostile-decode"])
        self.assertEqual(len(findings), 4)

    def test_allows_safe_swift_int_conversions(self):
        diff = make_diff(
            "RoastEngine/Sources/Metrics.swift",
            [
                "let a = Int(42)",
                "let b = Int(3.0)",
                'let c = Int("123")',
                "let d = Int(exactly: date.timeIntervalSince1970)",
                "let e = Int(clamping: rawUInt64)",
                "let f = Int(items.count)",
                "let g = Int(userText)",
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["hostile-decode"])
        self.assertEqual(findings, [])

    def test_flags_ts_unguarded_formdata_string_calls(self):
        diff = make_diff(
            "app/routes/contact.ts",
            [
                'const email = formData.get("email").trim();',
                'const optionalEmail = formData.get("backup")?.trim();',
                'const name = (formData.get("name") as string).toLowerCase();',
                'const rawNote = formData.get("note");',
                "const note = rawNote.trim();",
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["hostile-decode"])
        self.assertEqual(len(findings), 4)

    def test_allows_ts_formdata_with_typeof_string_guard(self):
        diff = make_diff(
            "app/routes/contact.ts",
            [
                'const rawEmail = formData.get("email");',
                'if (typeof rawEmail !== "string") { return new Response("Bad", { status: 400 }); }',
                "const email = rawEmail.trim();",
                'const rawTag = formData.get("tag");',
                'const tag = typeof rawTag === "string" ? rawTag.trim() : "";',
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["hostile-decode"])
        self.assertEqual(findings, [])


class UnicodeTruncationGuardTests(unittest.TestCase):
    def test_flags_utf16_truncation_on_display_strings(self):
        diff = make_diff(
            "src/lib/format.ts",
            [
                "const shortCaption = caption.slice(0, 80);",
                "const credit = attribution.substring(0, 40);",
                "const clean = input.trim().slice(0, 60);",
                "export function truncate(value: string, n: number) { return value.slice(0, n); }",
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["unicode-truncation"])
        self.assertEqual(len(findings), 4)

    def test_allows_grapheme_and_codepoint_safe_slicing_and_arrays(self):
        diff = make_diff(
            "src/lib/format.ts",
            [
                'const safe1 = Array.from(caption).slice(0, 80).join("");',
                'const safe2 = [...attribution].slice(0, 40).join("");',
                'const seg = new Intl.Segmenter("en", { granularity: "grapheme" });',
                'const safe3 = Array.from(seg.segment(caption), (s) => s.segment).slice(0, 80).join("");',
                "const names = users.slice(0, 5)",
                "messages.slice(0, 50)",
                "comments.slice(0, 3)",
                'url.substring(0, url.indexOf("?"))',
                "const topFive = items.slice(0, 5);",
                "function renderTitles(rows: Row[]) { return rows.slice(0, 5); }",
                "const shortSha = commitSha.slice(0, 7);",
                "const dayKey = isoDate.substring(0, 10);",
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["unicode-truncation"])
        self.assertEqual(findings, [])

    def test_empty_escape_hatch_reason_does_not_suppress(self):
        diff = make_diff(
            "src/lib/format.ts",
            [
                "const shortCaption = caption.slice(0, 80); // sdlc-guard-ignore:",
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["unicode-truncation"])
        self.assertEqual(len(findings), 1)


class PureCoreTestsGuardTests(unittest.TestCase):
    def test_flags_pure_core_edit_without_test_file(self):
        diff = make_diff(
            "RoastEngine/Sources/RoastCurve.swift",
            ["public func rateOfRise() -> Double { 12.0 }"],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["pure-core-tests"])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].rule, "pure-core-tests")

    def test_passes_when_paired_with_test_file(self):
        diff = (
            make_diff("LoopYearEngine/Sources/Timeline.swift", ["public struct Timeline {}"])
            + make_diff("LoopYearEngine/Tests/TimelineInvariantTests.swift", ["func testNoGap() {}"])
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["pure-core-tests"])
        self.assertEqual(findings, [])

    def test_passes_when_ts_pure_core_paired_with_test_file(self):
        diff = (
            make_diff("src/lib/billing.ts", ["export function total(a: number) { return a; }"])
            + make_diff("src/lib/billing.test.ts", ["test('total', () => {});"])
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["pure-core-tests"])
        self.assertEqual(findings, [])

    def test_passes_with_pr_body_invariant_exempt(self):
        diff = make_diff(
            "KoinoriMorph/Sources/Palette.swift",
            ["public let accentHex = 0x112233"],
        )
        findings = sdlc_guards.evaluate_diff(
            diff,
            rules=["pure-core-tests"],
            pr_body="## Summary\nPalette constant tweak.\n\ninvariant-exempt: pure colour constant with no logic change",
        )
        self.assertEqual(findings, [])

    def test_rejects_empty_or_commented_invariant_exempt(self):
        diff = make_diff(
            "app/lib/calc.ts",
            ["export const factor = 2;"],
        )
        findings = sdlc_guards.evaluate_diff(
            diff,
            rules=["pure-core-tests"],
            pr_body="<!-- invariant-exempt: template hint -->\ninvariant-exempt:   ",
        )
        self.assertEqual(len(findings), 1)

    def test_ignores_non_pure_core_files_and_test_only_edits(self):
        diff = (
            make_diff("App/Views/HomeView.swift", ["struct HomeView {}"])
            + make_diff("src/lib/helper.test.ts", ["test('ok', () => {});"])
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["pure-core-tests"])
        self.assertEqual(findings, [])


class ProviderAgnosticGuardTests(unittest.TestCase):
    def test_flags_hardcoded_providers_in_workflows_scripts_openspec(self):
        diff = (
            make_diff(".github/workflows/review.yml", [f"  MODEL: {VENDOR_E}"])
            + make_diff("scripts/run-agent.sh", [f'export {VENDOR_A.upper()}_API_KEY="$TOKEN"'])
            + make_diff("openspec/changes/ai-step/proposal.md", [f"Run {VENDOR_C} and {VENDOR_D} in CI."])
            + make_diff("scripts/helper.py", [f'cli = "{VENDOR_F}"', f'sdk = "{VENDOR_B}"'])
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["provider-agnostic"])
        self.assertEqual(len(findings), 5)

    def test_allows_docs_schemas_outside_dirs_and_escape_hatch(self):
        diff = (
            make_diff("docs/notes.md", [f"Compared {VENDOR_A} and {VENDOR_C}."])
            + make_diff("scripts/README.md", [f"Supports {VENDOR_D} via config."])
            + make_diff("scripts/schemas/provider.schema.json", [f'"enum": ["{VENDOR_A}", "{VENDOR_B}"]'])
            + make_diff("openspec/ai-providers.json", [f'{{"default": "{VENDOR_D}"}}'])
            + make_diff(".github/workflows/custom.yml", [f"# {VENDOR_C} note  # sdlc-guard-ignore: legacy migration ref"])
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["provider-agnostic"])
        self.assertEqual(findings, [])

    def test_does_not_flag_substrings_or_disk_partition_gpt(self):
        diff = make_diff(
            "scripts/disk-check.sh",
            [
                "echo 'Checking GPT partition table and coherent codec include path'",
            ],
        )
        findings = sdlc_guards.evaluate_diff(diff, rules=["provider-agnostic"])
        self.assertEqual(findings, [])


class SurfaceRippleGuardTests(unittest.TestCase):
    VALID_TABLE_BODY = """\
## Summary
Add craft switcher to the project detail sheet.

## Surface Ripple

| Surface | Status | Notes |
|---|---|---|
| Onboarding / Welcome flow | n/a | Craft selection happens after onboarding |
| Paywall / Pricing | updated | Updated Pro tier bullet copy |
| Settings / Defaults | n/a (uses existing default craft) | |
| Exports / Share / Print | tracked #142 | Add craft badge to PDF export |
| Widgets / Notifications / Intents | n/a | Widget shows active project count only |
| Help / FAQ / Glossary / Empty states | updated | Added glossary entry for new craft |
| App Store listing | tracked (Frazzled-Productions/ops#210) | Refresh screenshots before release |
| Marketing website | tracked https://github.com/Frazzled-Productions/website/issues/88 | Update landing page copy |
"""

    VALID_BULLET_BODY = """\
## Surface Ripple
- **Onboarding:** n/a (no welcome flow changes)
- **Paywall/Pricing:** updated - refreshed feature list
- **Settings/Defaults:** n/a (no default changed)
- **Exports/Share/Print:** tracked #123
- **Widgets/Notifications/Intents:** n/a (widget unaffected)
- **Help/FAQ/Glossary/Empty states:** updated
- **App Store listing:** tracked (#124)
- **Marketing website:** n/a (internal layout tweak)
"""

    VALID_NUMBERED_SKILL_BODY = """\
### Surface Ripple Checklist
1. Onboarding / Welcome flow - updated
2. Paywall & Pro feature copy - n/a (not gated)
3. Settings & Defaults - n/a (uses existing default)
4. Exports / Share / Print / Keepsakes - tracked #301
5. Widgets / Live Activities / Notifications / Intents - updated
6. Help / FAQ / Glossary / Empty states - n/a (copy unchanged)
7. App Store screenshots, description, keywords & What's New - tracked #302
8. Marketing website / landing page (`frazzledproductions.com` / `koinori.com`) - n/a (landing page unaffected)
"""

    def test_passes_with_complete_table_bullet_and_numbered_sections(self):
        diff = make_diff("App/Views/ProjectDetailView.swift", ["struct ProjectDetailView: View {}"])
        for body in (self.VALID_TABLE_BODY, self.VALID_BULLET_BODY, self.VALID_NUMBERED_SKILL_BODY):
            with self.subTest(body=body.splitlines()[0]):
                findings = sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body=body)
                self.assertEqual(findings, [])

    def test_passes_with_numbered_column_table_and_checkbox_list(self):
        diff = make_diff("src/components/PricingCard.tsx", ["export function PricingCard() { return <div />; }"])
        numbered_table = """\
## Surface Ripple
| # | Surface | Status |
|---|---|---|
| 1 | Onboarding | n/a (no welcome change) |
| 2 | Paywall / Pricing | `updated` |
| 3 | Settings / Defaults | `n/a` (defaults unchanged) |
| 4 | Exports / Share / Print | `tracked` #12 |
| 5 | Widgets / Notifications / Intents | n/a (no widget impact) |
| 6 | Help / FAQ / Glossary / Empty states | updated |
| 7 | App Store listing | tracked (#13) |
| 8 | Marketing website | updated |
"""
        checkbox_list = """\
## Surface Ripple
- [x] Onboarding: n/a (no onboarding step changed)
- [x] Paywall / Pricing: updated
- [x] Settings / Defaults: n/a (no new preference)
- [x] Exports / Share / Print: tracked #44
- [x] Widgets / Notifications / Intents: n/a (no widget copy changed)
- [x] Help / FAQ / Glossary / Empty states: n/a (help text unchanged)
- [x] App Store listing: n/a (no listing copy impact)
- [x] Marketing website: tracked #45
"""
        self.assertEqual(sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body=numbered_table), [])
        self.assertEqual(sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body=checkbox_list), [])

    def test_passes_with_explicit_none_refactor_exemption(self):
        diff = make_diff("App/Views/HeaderView.swift", ["let spacing: CGFloat = 12"])
        em_dash = chr(0x2014)
        bodies = [
            "## Summary\nExtract helper.\n\nSurface Ripple: none - pure internal refactor extracting subview",
            "Surface Ripple: none -- internal rename of private SwiftUI helper",
            f"Surface Ripple: none {em_dash} internal layout refactor with zero user-facing change",
            "## Surface Ripple\nnone - purely internal view decomposition, no UI behaviour change",
        ]
        for body in bodies:
            with self.subTest(body=body):
                findings = sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body=body)
                self.assertEqual(findings, [])

    def test_fails_when_section_missing_on_ios_web_css_strings_or_deleted_ui(self):
        cases = [
            make_diff("App/Views/PaywallView.swift", ["struct PaywallView: View {}"]),
            make_diff("src/components/PricingBanner.tsx", ["export const PricingBanner = () => <section />;"]),
            make_diff("app/pricing/page.tsx", ["export default function Pricing() { return <main />; }"]),
            make_diff("src/styles/theme.css", [".card { padding: 16px; }"]),
            make_diff("Koinori/Resources/Localizable.xcstrings", ['"welcome": "Hello"']),
            (
                "diff --git a/App/Views/LegacySheet.swift b/App/Views/LegacySheet.swift\n"
                "deleted file mode 100644\n"
                "--- a/App/Views/LegacySheet.swift\n"
                "+++ /dev/null\n"
                "@@ -1,1 +0,0 @@\n"
                "-struct LegacySheet: View {}\n"
            ),
        ]
        for diff in cases:
            with self.subTest(diff=diff.splitlines()[0]):
                findings = sdlc_guards.evaluate_diff(
                    diff,
                    rules=["surface-ripple"],
                    pr_body="## Summary\nTweaked UI layout.",
                )
                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0].rule, "surface-ripple")
                self.assertIn("Surface Ripple", findings[0].message)

    def test_fails_when_none_exemption_lacks_reason_or_is_commented(self):
        diff = make_diff("App/Views/SettingsView.swift", ["let toggle = true"])
        bad_bodies = [
            "Surface Ripple: none",
            "Surface Ripple: none - ",
            "Surface Ripple: none - TODO",
            "Surface Ripple: none - ok",
            "Surface Ripple: none - xxxxx",
            "Surface Ripple: none - xxxxx yyyyy",
            "Surface Ripple: none (seems fine lol)",
            "Surface Ripple: none - looks fine",
            "Surface Ripple: none - refactoring",
            "Surface Ripple: none - test test test",
            "Surface Ripple: none - TODO fix later",
            "<!-- Surface Ripple: none - template hint inside HTML comment -->",
        ]
        for body in bad_bodies:
            with self.subTest(body=body):
                findings = sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body=body)
                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0].rule, "surface-ripple")

    def test_rejects_fenced_code_blocks_and_stray_none_overriding_table(self):
        diff = make_diff("App/Views/SettingsView.swift", ["struct SettingsView: View {}"])
        fenced_backtick_none = (
            "## Summary\nExample exemption:\n"
            "```markdown\n"
            "Surface Ripple: none - pure internal refactor extracting subview\n"
            "```\n"
        )
        fenced_tilde_table = (
            "## Summary\nTemplate example:\n"
            "~~~markdown\n"
            + self.VALID_BULLET_BODY
            + "~~~\n"
        )
        stray_none_outside_invalid_table = (
            "## Summary\nSurface Ripple: none - pure internal refactor extracting subview\n\n"
            "## Surface Ripple\n"
            "| Surface | Status |\n"
            "|---|---|\n"
            "| Onboarding | |\n"
        )
        stray_none_inside_invalid_table = (
            "## Surface Ripple\n"
            "none - pure internal refactor extracting subview\n"
            "| Onboarding | |\n"
        )
        for body in (
            fenced_backtick_none,
            fenced_tilde_table,
            stray_none_outside_invalid_table,
            stray_none_inside_invalid_table,
        ):
            with self.subTest(body=body.splitlines()[0]):
                findings = sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body=body)
                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0].rule, "surface-ripple")

    def test_rejects_bare_na_empty_na_parens_and_uncertain_updated_or_tracked(self):
        diff = make_diff("src/components/Navbar.tsx", ["export function Navbar() { return <nav />; }"])
        bad_statuses = """\
## Surface Ripple
- Onboarding: n/a
- Paywall / Pricing: n/a()
- Settings / Defaults: n/a (   )
- Exports / Share / Print: n/a (TODO)
- Widgets / Notifications / Intents: n/a (xxxxx)
- Help / FAQ / Glossary / Empty states: updated?
- App Store listing: updated (?)
- Marketing website: tracked? #123
"""
        findings = sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body=bad_statuses)
        self.assertEqual(len(findings), 1)
        self.assertIn("n/a (<reason>)", findings[0].message)
        for surface in (
            "Onboarding",
            "Paywall / Pricing",
            "Settings / Defaults",
            "Exports / Share / Print",
            "Widgets / Notifications / Intents",
            "Help / FAQ / Glossary / Empty states",
            "App Store listing",
            "Marketing website",
        ):
            self.assertIn(surface, findings[0].message)

    def test_rejects_duplicate_surface_rows(self):
        diff = make_diff("App/Views/HomeView.swift", ["struct HomeView: View {}"])
        dup_overwriting_invalid = """\
## Surface Ripple
| Surface | Status |
|---|---|
| Onboarding | |
| Onboarding | n/a (welcome flow unchanged) |
| Paywall / Pricing | updated |
| Settings / Defaults | n/a (no default changed) |
| Exports / Share / Print | tracked #123 |
| Widgets / Notifications / Intents | n/a (no widget impact) |
| Help / FAQ / Glossary / Empty states | updated |
| App Store listing | n/a (no store copy change) |
| Marketing website | n/a (no landing page impact) |
"""
        dup_both_valid = """\
## Surface Ripple
- Onboarding: n/a (welcome flow unchanged)
- Paywall / Pricing: updated
- Paywall / Pricing: n/a (not a Pro feature)
- Settings / Defaults: n/a (no default changed)
- Exports / Share / Print: tracked #123
- Widgets / Notifications / Intents: n/a (no widget impact)
- Help / FAQ / Glossary / Empty states: updated
- App Store listing: n/a (no store copy change)
- Marketing website: n/a (no landing page impact)
"""
        f1 = sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body=dup_overwriting_invalid)
        self.assertEqual(len(f1), 1)
        self.assertIn("Onboarding", f1[0].message)
        self.assertIn("duplicate", f1[0].message.lower())

        f2 = sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body=dup_both_valid)
        self.assertEqual(len(f2), 1)
        self.assertIn("Paywall / Pricing", f2[0].message)
        self.assertIn("duplicate", f2[0].message.lower())

    def test_handles_h5_h6_headings_and_detects_i18n_mdx_and_template_tsx(self):
        ui_cases = [
            make_diff("src/i18n/en.json", ['"cta": "Upgrade"']),
            make_diff("src/content/pricing.mdx", ["# Pro pricing"]),
            make_diff("templates/EmailReceipt.tsx", ["export const EmailReceipt = () => <div />;"]),
        ]
        for diff in ui_cases:
            with self.subTest(diff=diff.splitlines()[0]):
                findings = sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body="")
                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0].rule, "surface-ripple")

        # YAML under templates/ (for example templates/dependabot.yml) stays exempt.
        self.assertEqual(
            sdlc_guards.evaluate_diff(
                make_diff("templates/dependabot.yml", ["version: 2"]),
                rules=["surface-ripple"],
                pr_body="",
            ),
            [],
        )

        # h5/h6 Surface Ripple headings work, and h5/h6 headings terminate the section cleanly.
        diff = make_diff("App/Views/HomeView.swift", ["struct HomeView: View {}"])
        h5_body = self.VALID_BULLET_BODY.replace("## Surface Ripple", "##### Surface Ripple")
        self.assertEqual(sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body=h5_body), [])

        truncated_by_h5 = """\
## Surface Ripple
- Onboarding: n/a (no welcome change)
- Paywall / Pricing: updated
- Settings / Defaults: n/a (no default change)
- Exports / Share / Print: tracked #123
- Widgets / Notifications / Intents: n/a (no widget impact)
- Help / FAQ / Glossary / Empty states: updated
##### Other notes
- App Store listing: n/a (outside section)
- Marketing website: n/a (outside section)
"""
        findings = sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body=truncated_by_h5)
        self.assertEqual(len(findings), 1)
        self.assertIn("App Store listing", findings[0].message)
        self.assertIn("Marketing website", findings[0].message)

    def test_fails_when_surface_is_missing_blank_placeholder_or_tracked_without_issue(self):
        diff = make_diff("src/components/Navbar.tsx", ["export function Navbar() { return <nav />; }"])

        missing_two = """\
## Surface Ripple
- Onboarding: n/a (welcome unchanged)
- Paywall / Pricing: updated
- Settings / Defaults: n/a (defaults unchanged)
- Exports / Share / Print: n/a (exports unchanged)
- Widgets / Notifications / Intents: n/a (widgets unchanged)
- Help / FAQ / Glossary / Empty states: updated
"""
        findings_missing = sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body=missing_two)
        self.assertEqual(len(findings_missing), 1)
        self.assertIn("App Store listing", findings_missing[0].message)
        self.assertIn("Marketing website", findings_missing[0].message)

        blank_surface = """\
## Surface Ripple
| Surface | Status |
|---|---|
| Onboarding | |
| Paywall / Pricing | updated |
| Settings / Defaults | n/a (defaults unchanged) |
| Exports / Share / Print | tracked #123 |
| Widgets / Notifications / Intents | n/a (widgets unchanged) |
| Help / FAQ / Glossary / Empty states | updated |
| App Store listing | n/a (listing unchanged) |
| Marketing website | n/a (site unchanged) |
"""
        findings_blank = sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body=blank_surface)
        self.assertEqual(len(findings_blank), 1)
        self.assertIn("Onboarding", findings_blank[0].message)

        placeholder_and_bad_tracked = """\
## Surface Ripple
- Onboarding: updated / n/a / tracked #issue
- Paywall / Pricing: TODO
- Settings / Defaults: -
- Exports / Share / Print: tracked #issue
- Widgets / Notifications / Intents: tracked
- Help / FAQ / Glossary / Empty states: tracked #0
- [x] App Store listing
- Marketing website: looks fine
"""
        findings_bad = sdlc_guards.evaluate_diff(
            diff, rules=["surface-ripple"], pr_body=placeholder_and_bad_tracked
        )
        self.assertEqual(len(findings_bad), 1)
        for surface in (
            "Onboarding",
            "Paywall / Pricing",
            "Settings / Defaults",
            "Exports / Share / Print",
            "Widgets / Notifications / Intents",
            "Help / FAQ / Glossary / Empty states",
            "App Store listing",
            "Marketing website",
        ):
            self.assertIn(surface, findings_bad[0].message)

        collapsed_row = """\
## Surface Ripple
- Onboarding, Paywall / Pricing, Settings / Defaults, Exports / Share / Print, Widgets / Notifications / Intents, Help / FAQ / Glossary / Empty states, App Store listing, Marketing website: n/a
"""
        findings_collapsed = sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body=collapsed_row)
        self.assertEqual(len(findings_collapsed), 1)

    def test_exempts_docs_only_test_only_ci_infra_and_pure_core_only_diffs(self):
        exempt_diffs = [
            # Docs-only
            make_diff("README.md", ["Updated docs."])
            + make_diff("docs/sdlc-guards.md", ["Added rule table."])
            + make_diff("openspec/changes/x/proposal.md", ["## Oracle\nRun pytest."]),
            # Test-only (including UI view tests, TSX tests, snapshots, stories)
            make_diff("App/Views/HomeViewTests.swift", ["func testRender() {}"])
            + make_diff("src/components/PricingCard.test.tsx", ["test('renders', () => {});"])
            + make_diff("e2e/paywall.spec.tsx", ["test('paywall', async () => {});"])
            + make_diff("src/components/__snapshots__/Card.tsx.snap", ["exports[`a`] = `b`;"])
            + make_diff("src/components/Card.stories.tsx", ["export default {};"]),
            # Pure CI / infra / tooling
            make_diff(".github/workflows/sdlc-guards.yml", ["      mode: enforce"])
            + make_diff("tools/ci/sdlc_guards.py", ["X = 1"])
            + make_diff("scripts/deploy.sh", ["echo ok"])
            + make_diff("package.json", ['  "private": true']),
            # Pure-core engine and backend API routes only
            make_diff("RoastEngine/Sources/RoastStyle.swift", ["public enum RoastStyle { case light }"])
            + make_diff("src/lib/billing.ts", ["export const tax = 0.2;"])
            + make_diff("app/routes/contact.ts", ["export const post = () => null;"]),
        ]
        for diff in exempt_diffs:
            with self.subTest(first=diff.splitlines()[0]):
                findings = sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body="")
                self.assertEqual(findings, [])

    def test_exempts_promotion_prs_and_non_pr_events(self):
        diff = make_diff("App/Views/HomeView.swift", ["struct HomeView: View {}"])
        # qa -> main and release/* -> main promotion PRs are exempt
        self.assertEqual(
            sdlc_guards.evaluate_diff(
                diff, rules=["surface-ripple"], pr_body="", base_ref="main", head_ref="qa"
            ),
            [],
        )
        self.assertEqual(
            sdlc_guards.evaluate_diff(
                diff, rules=["surface-ripple"], pr_body="", base_ref="main", head_ref="release/2.1"
            ),
            [],
        )
        # Normal feature PR targeting main or qa is NOT exempt
        self.assertEqual(
            len(
                sdlc_guards.evaluate_diff(
                    diff, rules=["surface-ripple"], pr_body="", base_ref="qa", head_ref="feat/paywall"
                )
            ),
            1,
        )
        self.assertEqual(
            len(
                sdlc_guards.evaluate_diff(
                    diff, rules=["surface-ripple"], pr_body="", base_ref="main", head_ref="feat/paywall"
                )
            ),
            1,
        )
        # merge_group and push events have no PR body and are exempt
        self.assertEqual(
            sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body="", event_name="merge_group"),
            [],
        )
        self.assertEqual(
            sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body="", event_name="push"),
            [],
        )

    def test_custom_ui_paths_override_and_cli_event_payload(self):
        diff = make_diff("content/landing.md", ["# New headline"])
        # Default rules treat markdown as docs-only
        self.assertEqual(sdlc_guards.evaluate_diff(diff, rules=["surface-ripple"], pr_body=""), [])
        # Custom ui_paths explicitly opts content/*.md in
        self.assertEqual(
            len(
                sdlc_guards.evaluate_diff(
                    diff, rules=["surface-ripple"], ui_paths=["content/**/*.md"], pr_body=""
                )
            ),
            1,
        )

        # CLI reads event payload for PR body (including null), base.ref, head.ref, and --event-name
        ui_diff = make_diff("App/Views/HomeView.swift", ["struct HomeView: View {}"])
        with tempfile.TemporaryDirectory() as tmp:
            diff_file = pathlib.Path(tmp) / "ui.diff"
            diff_file.write_text(ui_diff, encoding="utf-8")

            pr_missing = pathlib.Path(tmp) / "pr_missing.json"
            pr_missing.write_text(
                json.dumps({"pull_request": {"body": None, "base": {"ref": "qa"}, "head": {"ref": "feat/ui"}}}),
                encoding="utf-8",
            )
            proc_fail = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_PATH),
                    "--diff-file",
                    str(diff_file),
                    "--event-name",
                    "pull_request",
                    "--event-path",
                    str(pr_missing),
                    "--mode",
                    "enforce",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_fail.returncode, 1)
            self.assertIn("[surface-ripple]", proc_fail.stdout)

            pr_promo = pathlib.Path(tmp) / "pr_promo.json"
            pr_promo.write_text(
                json.dumps({"pull_request": {"body": "", "base": {"ref": "main"}, "head": {"ref": "qa"}}}),
                encoding="utf-8",
            )
            proc_promo = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_PATH),
                    "--diff-file",
                    str(diff_file),
                    "--event-name",
                    "pull_request",
                    "--event-path",
                    str(pr_promo),
                    "--mode",
                    "enforce",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_promo.returncode, 0, proc_promo.stdout + proc_promo.stderr)

            proc_mq = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_PATH),
                    "--diff-file",
                    str(diff_file),
                    "--event-name",
                    "merge_group",
                    "--mode",
                    "enforce",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_mq.returncode, 0, proc_mq.stdout + proc_mq.stderr)


class DiffScopingAndCliTests(unittest.TestCase):
    def test_untouched_legacy_lines_never_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = pathlib.Path(tmp)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "ci@example.test"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "CI"], cwd=repo, check=True)

            legacy_file = repo / "App" / "LegacyView.swift"
            legacy_file.parent.mkdir(parents=True)
            legacy_file.write_text(
                "ForEach(items, id: \\.name) { _ in }\n"
                "let d = Dictionary(uniqueKeysWithValues: pairs)\n"
                "// sdlc-guard-ignore: stable fixture\n"
                "let safe = 1\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "legacy"], cwd=repo, check=True)
            base = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
            ).stdout.strip()

            legacy_file = legacy_file.rename(repo / "Moved.swift")
            # Modify only a clean line; legacy traps remain untouched and MUST NOT fail.
            legacy_file.write_text(
                "ForEach(items, id: \\.name) { _ in }\n"
                "let d = Dictionary(uniqueKeysWithValues: pairs)\n"
                "// sdlc-guard-ignore: stable fixture\n"
                "ForEach(items, id: \\.title) {}\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "clean tweak"], cwd=repo, check=True)
            head = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
            ).stdout.strip()

            legacy_file.write_text("unrelated checkout content")
            proc = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "--base", base, "--head", head, "--mode", "enforce"],
                cwd=repo,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_cli_enforce_vs_warn_and_warn_rules(self):
        diff = make_diff("App/View.swift", ["ForEach(items, id: \\.name) { _ in }"])
        with tempfile.TemporaryDirectory() as tmp:
            diff_file = pathlib.Path(tmp) / "pr.diff"
            summary_file = pathlib.Path(tmp) / "summary.md"
            diff_file.write_text(diff, encoding="utf-8")

            proc_enforce = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_PATH),
                    "--diff-file",
                    str(diff_file),
                    "--mode",
                    "enforce",
                    "--summary-file",
                    str(summary_file),
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_enforce.returncode, 1)
            self.assertIn("::error file=App/View.swift,line=1::[display-string-key]", proc_enforce.stdout)
            self.assertIn("display-string-key", summary_file.read_text(encoding="utf-8"))

            proc_warn = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_PATH),
                    "--diff-file",
                    str(diff_file),
                    "--mode",
                    "warn",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_warn.returncode, 0)
            self.assertIn("::warning file=App/View.swift,line=1::[display-string-key]", proc_warn.stdout)

            proc_rule_warn = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_PATH),
                    "--diff-file",
                    str(diff_file),
                    "--mode",
                    "enforce",
                    "--warn-rules",
                    "display-string-key",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_rule_warn.returncode, 0)
            self.assertIn("::warning file=App/View.swift,line=1::[display-string-key]", proc_rule_warn.stdout)

    def test_disk_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            path = root / "scripts/bundle.js"
            path.parent.mkdir()
            lines = ["const x = 42;"] * 20000
            path.write_text("\n".join(lines))
            diff = make_diff("scripts/bundle.js", lines)
            start = time.process_time()
            with mock.patch.object(sdlc_guards, "_read_file_text", wraps=sdlc_guards._read_file_text) as read:
                self.assertEqual(sdlc_guards.evaluate_diff(diff, repo_root=root), [])
                read.assert_called_once()
            self.assertLess(time.process_time() - start, 2)

    def test_invalid_revision(self):
        proc = subprocess.run([sys.executable, str(SCRIPT_PATH), "--base", "deadbeef"],
                              cwd=SCRIPT_PATH.parent, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("git diff failed", proc.stderr)

    def test_paths_status_and_context(self):
        diff = (
            'diff --git a/empty file b/empty file\nnew file mode 100644\n'
            'diff --git a/img b/img\nBinary files a/img and b/img differ\n'
            'diff --git a/gone b/gone\ndeleted file mode 100644\n--- a/gone\n+++ /dev/null\n'
            'diff --git a/x b/x\n--- a/x\n+++ "b/é\\t\\303\\251.ts"\n'
            '@@ -3,1 +3,3 @@\n context\n+one\u2028two\x0c\n+three\n'
        )
        files = sdlc_guards.parse_unified_diff(diff)
        self.assertEqual([(f.path, f.status) for f in files],
                         [("empty file", "A"), ("img", "M"), ("gone", "D"), ("é\té.ts", "M")])
        self.assertEqual(files[-1].added_lines, ((4, "one\u2028two\x0c"), (5, "three")))

    def test_provider_command_and_instruction_reference(self):
        diff = (make_diff("scripts/x.sh", [f"{VENDOR_C} --help"])
                + make_diff(".github/workflows/x.yml", [f"  - run: {VENDOR_C} --version"])
                + make_diff("openspec/x.md", [f"Read {VENDOR_C.upper()}.md"]))
        self.assertEqual(sdlc_guards.evaluate_diff(diff), [])

    def test_core_scope(self):
        diff = make_diff("src/lib/a.ts", ["x"]) + make_diff("other/a.test.ts", ["x"])
        self.assertEqual(len(sdlc_guards.evaluate_diff(diff)), 1)
        self.assertEqual(sdlc_guards.evaluate_diff(make_diff("lib/ui.dart", ["x"])), [])

    def test_annotation_limit_and_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "patch"
            path.write_text(make_diff("a,b:c.ts", ["caption.slice(0, 5)"] * 12))
            proc = subprocess.run([sys.executable, str(SCRIPT_PATH), "--diff-file", str(path)],
                                  cwd=tmp, capture_output=True, text=True)
            self.assertEqual(proc.stdout.count("::error file=a%2Cb%3Ac.ts"), 10)
            self.assertIn("12 error(s)", proc.stdout)

    def test_runtime_is_well_under_two_seconds_on_large_diff(self):
        chunks = [
            make_diff(f"App/Views/View{i}.swift", [f"let value{j} = {j}" for j in range(50)])
            for i in range(40)
        ]
        big_diff = "".join(chunks)
        start = time.monotonic()
        findings = sdlc_guards.evaluate_diff(big_diff, pr_body=SurfaceRippleGuardTests.VALID_TABLE_BODY)
        elapsed = time.monotonic() - start
        self.assertEqual(findings, [])
        self.assertLess(elapsed, 2.0, f"Guard suite took {elapsed:.3f}s on 2000 added lines")


class WorkflowAndDocsHygieneTests(unittest.TestCase):
    def test_workflow_shape_pins_and_light_runner(self):
        text = WORKFLOW_PATH.read_text(encoding="utf-8")
        doc_text = DOC_PATH.read_text(encoding="utf-8")
        self.assertIn("workflow_call:", text)
        self.assertIn("vars.LIGHT_RUNNER", text)
        self.assertIn("github.event.merge_group.head_sha", text)
        self.assertIn("Unsupported event", text)
        self.assertNotIn("result=pass", text)
        self.assertIn("surface-ripple", text)
        self.assertIn("--event-name", text)
        self.assertIn("--ui-paths", text)
        self.assertIn("vars.LIGHT_RUNNER", doc_text)
        self.assertIn("surface-ripple", doc_text)
        self.assertIn("n/a (<reason>)", doc_text)
        self.assertRegex(text, r"actions/checkout@[0-9a-f]{40}")
        self.assertIn("persist-credentials: false", text)
        # Required check job must have no job-level `if:`.
        jobs = text.split("\njobs:\n", 1)[1]
        self.assertIsNone(re.search(r"^    if:", jobs, re.M))
        # Fetch guard verifies workflow_sha against FETCH_HEAD and HEAD.
        self.assertIn('rev-parse --verify --quiet "$TOOLS_SHA^{commit}"', text)
        self.assertIn('rev-parse "FETCH_HEAD^{commit}"', text)
        self.assertIn("Fetched the wrong tools commit.", text)
        # Never interpolate inputs directly inside run scripts.
        for m in re.finditer(r"run:\s*\|\n((?:          .*\n|\n)*)", text):
            self.assertNotIn("${{ inputs.", m.group(1))

    def test_new_files_have_no_em_dashes_or_hardcoded_providers(self):
        em_dash = chr(0x2014)
        for path in (SCRIPT_PATH, pathlib.Path(__file__), WORKFLOW_PATH, DOC_PATH):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(em_dash, text, f"Em dash found in {path}")
            for token in (VENDOR_A, VENDOR_B, VENDOR_C, VENDOR_D, VENDOR_E, VENDOR_F):
                self.assertIsNone(
                    re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", text, re.I),
                    f"Hardcoded provider token found in {path}",
                )


if __name__ == "__main__":
    unittest.main()
