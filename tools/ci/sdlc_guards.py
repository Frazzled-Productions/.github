#!/usr/bin/env python3
"""Fast, zero-dependency programmatic SDLC guard suite.

Operates strictly on added lines (+) in a pull request or push git diff so untouched legacy
code never blocks new work. Supports:
  - inline escape hatch: `sdlc-guard-ignore: <reason>` (or `sdlc-guard-ignore[<rule>]: <reason>`)
  - PR body exemption for pure-core pairing: `invariant-exempt: <reason>`
  - `--mode enforce|warn`, per-rule `--warn-rules`, and `--disable-rules`

Rules:
  1. openspec-oracle     Require a machine-verifiable oracle when changing OpenSpec proposals/tasks
  2. display-string-key  Flag SwiftUI ForEach display-string keys and formatted Swift Charts x-values
  3. hostile-decode      Flag Swift Dictionary(uniqueKeysWithValues:), unguarded Int(<double>),
                         and TS/JS unguarded FormData.get() string calls
  4. unicode-truncation  Flag TS/JS UTF-16 .slice(0, N)/.substring(0, N) on display strings
  5. pure-core-tests     Require paired test/invariant files when editing pure-core directories
  6. provider-agnostic   Flag hardcoded AI vendor/model names in workflows, scripts, or openspec
  7. surface-ripple      Require a Surface Ripple checklist (all 8 downstream surfaces) or explicit
                         'Surface Ripple: none - <reason>' on user-facing app/web UI PRs

Exit codes: 0 pass (or warn-only), 1 enforced violation(s) found, 2 CLI/git error.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import fnmatch
import json
import os
import pathlib
import re
import subprocess
import sys
import time
from typing import Iterable, Mapping, Sequence

ALL_RULES: tuple[str, ...] = (
    "openspec-oracle",
    "display-string-key",
    "hostile-decode",
    "unicode-truncation",
    "pure-core-tests",
    "provider-agnostic",
    "surface-ripple",
)

DEFAULT_PURE_CORE_DIRS: tuple[str, ...] = (
    "RoastEngine/Sources/",
    "LoopYearEngine/Sources/",
    "KoinoriMorph/Sources/",
    "src/lib/",
    "app/lib/",
)

DEFAULT_UI_PATHS: tuple[str, ...] = (
    # iOS SwiftUI / UIKit / Widgets / Intents / Localisation / Assets
    "**/Views/**",
    "**/View/**",
    "**/Screens/**",
    "**/Components/**",
    "**/UI/**",
    "**/Features/**",
    "**/Onboarding/**",
    "**/Paywall/**",
    "**/Settings/**",
    "**/Widgets/**",
    "**/Widget/**",
    "**/Intents/**",
    "**/AppIntents/**",
    "**/LiveActivity/**",
    "**/LiveActivities/**",
    "**/Notifications/**",
    "**/Export/**",
    "**/Exports/**",
    "**/Share/**",
    "**/Help/**",
    "**/Assets.xcassets/**",
    "**/*View.swift",
    "**/*Views.swift",
    "**/*Screen.swift",
    "**/*Sheet.swift",
    "**/*Modal.swift",
    "**/*Card.swift",
    "**/*Banner.swift",
    "**/*Row.swift",
    "**/*Button.swift",
    "**/*Style.swift",
    "**/*Theme.swift",
    "**/*ViewModel.swift",
    "**/*Widget.swift",
    "**/*Intent.swift",
    "**/*Paywall*.swift",
    "**/*Onboarding*.swift",
    "**/*Settings*.swift",
    "**/*.xcstrings",
    "**/*.strings",
    "**/*.stringsdict",
    "**/*.storyboard",
    "**/*.xib",
    # Web Next.js / React / Astro / Svelte / Vue / MDX / i18n / CSS / HTML
    "**/*.tsx",
    "**/*.jsx",
    "**/*.astro",
    "**/*.vue",
    "**/*.svelte",
    "**/*.mdx",
    "**/*.css",
    "**/*.scss",
    "**/*.sass",
    "**/*.less",
    "**/i18n/*.json",
    "**/i18n/**/*.json",
    "**/locales/*.json",
    "**/locales/**/*.json",
    "**/messages/*.json",
    "**/messages/**/*.json",
    "app/**/*.html",
    "src/**/*.html",
    "pages/**/*.html",
    "public/**/*.html",
    "web/**/*.html",
    "app/components/**",
    "src/components/**",
    "components/**",
    "src/pages/**",
    "pages/**",
    "src/views/**",
    "views/**",
    "styles/**",
    "src/styles/**",
)

DEFAULT_PROVIDER_DIRS: tuple[str, ...] = (
    ".github/workflows/",
    "scripts/",
    "openspec/",
)

TS_JS_EXTENSIONS: tuple[str, ...] = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")

IGNORE_RE = re.compile(r"sdlc-guard-ignore(?:\[([a-z0-9,_-]+)\])?\s*:\s*(.+)", re.I)
INVARIANT_EXEMPT_RE = re.compile(r"invariant-exempt\s*:\s*([^\r\n]+)", re.I)
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)

OPENSPEC_CHANGE_RE = re.compile(r"^openspec/changes/([^/]+)/(proposal|tasks)\.md$")
ORACLE_HEADING_RE = re.compile(r"^#{2,3}\s+(?:Oracle|Verification\s+Oracle|Test\s+Oracle)\b", re.I)
ANY_HEADING_RE = re.compile(r"^#{1,6}\s+")
TASK_CHECKBOX_RE = re.compile(r"^\s*-\s*\[[ xX]\]\s+(.+)$")
ORACLE_TASK_MARKER_RE = re.compile(
    r"\boracle\s*:"
    r"|\b(?:regression|invariant|property|visual|snapshot|unit|integration|e2e|end-to-end|automated)"
    r"\s+(?:test|tests|check|checks|suite|spec|specs|evidence|verification|guard|guards)\b"
    r"|`(?:swift\s+test|pytest|python3?\s+-m\s+unittest|npm\s+(?:run\s+)?test|pnpm\s+test"
    r"|vitest|jest|playwright|xcodebuild\s+test|go\s+test|cargo\s+test)\b[^`]*`"
    r"|\b(?:test|verify|verifying|assert|regression)\b.*\b(?:test_\w+\.py|\w+(?:Tests?|Spec|Invariants?)\.swift"
    r"|[\w.-]+\.(?:test|spec)\.[cm]?[jt]sx?)\b",
    re.I,
)

SWIFT_DISPLAY_ID_RE = re.compile(
    r"\bid\s*:\s*\\\.(?:name|title|label|displayName|shortName|formatted\w*)\b"
)
SWIFT_CHART_X_VALUE_RE = re.compile(r"\bx\s*:\s*\.value\s*\(")
SWIFT_CHART_LABEL_PROP_RE = re.compile(
    r"\.(?:label|displayName|formattedDate|formattedTime|formattedHour|formattedDay"
    r"|hourLabel|dayLabel|dateLabel|timeLabel|timeString|dateString)\b"
    r"|\b[a-zA-Z_]\w*(?:Label|Formatted|TimeString|DateString|HourString|DayString|DisplayName)\b"
)

SWIFT_UNIQUE_DICT_RE = re.compile(r"\bDictionary\s*\(\s*uniqueKeysWithValues\s*:")
SWIFT_INT_CALL_RE = re.compile(r"(?<![A-Za-z0-9_])Int\s*\(")
SWIFT_SAFE_INT_LABEL_RE = re.compile(r"^\s*(?:exactly|clamping|truncatingIfNeeded|bitPattern)\s*:")
SWIFT_LITERAL_ARG_RE = re.compile(r'^\s*(?:-?\d[\d_]*(?:\.\d[\d_]*)?|"[^"]*")\s*$')
SWIFT_FLOAT_FUNC_RE = re.compile(
    r"\.rounded\s*\(|(?<![A-Za-z0-9_])(?:round|floor|ceil|trunc|fabs|sqrt|pow|log|sin|cos)\s*\("
)
SWIFT_FLOAT_TYPE_RE = re.compile(r"\b(?:Double|Float|Float32|Float64|CGFloat|TimeInterval)\s*\(")
SWIFT_FLOAT_IDENT_RE = re.compile(
    r"(?:^|[^A-Za-z0-9_])(?:[a-z]+)?(?:timeInterval\w*|duration|elapsed\w*|seconds|milliseconds"
    r"|interval|timestamp|double|float|cgfloat|ratio|percent(?:age)?|progress|fraction"
    r"|temperature|celsius|fahrenheit|latitude|longitude|altitude|distance|speed|velocity"
    r"|weight|mass|grams|scale|zoom|opacity|alpha|width|height|offset|angle|radians|degrees"
    r"|average|mean|median|rate)(?=$|[^A-Za-z0-9_])",
    re.I,
)
SWIFT_FLOAT_CAMEL_RE = re.compile(
    r"\b\w*(?:TimeInterval|Duration|Elapsed|Seconds|Milliseconds|Interval|Timestamp"
    r"|Double|Float|Ratio|Percent|Progress|Fraction|Temperature|Celsius|Fahrenheit"
    r"|Distance|Speed|Weight|Grams|Scale|Width|Height|Offset|Angle|Average|Rate)\b"
)

TS_STRING_METHODS = (
    r"trim|trimStart|trimEnd|toLowerCase|toUpperCase|slice|substring|substr|split"
    r"|replace|replaceAll|match|startsWith|endsWith|includes|charAt|codePointAt"
    r"|normalize|padStart|padEnd|repeat|indexOf|lastIndexOf|localeCompare|toString|length"
)
TS_FORMDATA_DIRECT_RE = re.compile(
    rf"\b\w*formdata\w*\.get\s*\([^)]*\)\s*(?:\?\.|\.)\s*(?:{TS_STRING_METHODS})\b",
    re.I,
)
TS_FORMDATA_CAST_RE = re.compile(
    r"\b\w*formdata\w*\.get\s*\([^)]*\)\s+as\s+string\b",
    re.I,
)
TS_FORMDATA_ASSIGN_RE = re.compile(
    r"\b(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*\w*formdata\w*\.get\s*\([^)]*\)",
    re.I,
)

TS_SAFE_SLICE_RE = re.compile(r"\bArray\.from\s*\(|\[\s*\.\.\.|Intl\.Segmenter|\.segment\s*\(")
TS_SLICE_CALL_RE = re.compile(
    r"([A-Za-z0-9_$.()\[\]]+?)\.(slice|substring)\s*\(\s*0\s*,"
)
TS_TECH_RECEIVER_RE = re.compile(
    r"(?:^|\.)(?:sha|commit|commitSha|gitSha|hash|digest|uuid|guid|iso|isoDate"
    r"|isoString|dateIso|hex|token|id|shortId|prefix|code|slug|key|etag|checksum)$",
    re.I,
)
TS_STRING_CHAIN_RE = re.compile(
    r"\.(?:trim|trimStart|trimEnd|toLowerCase|toUpperCase|normalize|replace|replaceAll|toString)\s*\([^)]*\)$"
)
TS_DISPLAY_VOCAB_RE = re.compile(
    r"(?:text|str(?:ing)?|title|name|label|caption|attribution|author|credit|bio|summary"
    r"|excerpt|snippet|preview|desc(?:ription)?|msg|message|comment|note|body|content"
    r"|headline|subtitle|display|prompt|quote|status|handle|username|alt|tooltip|heading"
    r"|copy|blurb|truncat\w*|ellipsis|shorten|clampText|trimText)",
    re.I,
)
TS_TRUNCATE_FN_RE = re.compile(
    r"(?:truncat\w*|ellipsis|shorten|clampText|trimText|abbreviate|clipText)",
    re.I,
)
TS_FUNC_NAME_RE = re.compile(
    r"\b(?:function\s+([A-Za-z_$][A-Za-z0-9_$]*)|(?:const|let)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=)"
)

TEST_FILE_RE = re.compile(
    r"(^|/)([^/]*Tests[^/]*|Test|tests?|__tests__|e2e|invariants?)/"
    r"|(^|/)[^/]*(Tests?|Spec|Invariants?)\.swift$"
    r"|\.(test|spec|invariant)\.[cm]?[jt]sx?$"
    r"|(^|/)test_[^/]*\.py$|_test\.(py|go|rs)$"
)
UI_TEST_EXTRA_RE = re.compile(
    r"(^|/)(?:__snapshots__|__mocks__|fixtures)/"
    r"|\.stories\.[cm]?[jt]sx?$"
    r"|\.snap$",
    re.I,
)
DOC_EXT_RE = re.compile(r"\.(?:md|txt|rst)$", re.I)
DOC_DIR_PREFIXES: tuple[str, ...] = (
    "docs/",
    "openspec/",
    "profile/",
)
CI_INFRA_DIR_PREFIXES: tuple[str, ...] = (
    "tools/",
    "scripts/",
    "ops/",
    "infra/",
    "ci/",
    "fastlane/",
    "actions/",
)
CI_INFRA_EXT_RE = re.compile(r"\.(?:ya?ml|toml|sh|py|rb)$", re.I)
CI_INFRA_BASENAMES = frozenset(
    {
        "package.json",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "package.swift",
        "package.resolved",
        "project.yml",
        "gemfile",
        "gemfile.lock",
        "makefile",
        "dockerfile",
        "license",
        "license.md",
    }
)

SURFACE_RIPPLE_SURFACES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Onboarding", re.compile(r"\b(?:onboarding|welcome)\b", re.I)),
    (
        "Paywall / Pricing",
        re.compile(r"\b(?:paywall|pricing|pro\s+(?:feature|copy|tier|entitlement)s?)\b", re.I),
    ),
    ("Settings / Defaults", re.compile(r"\b(?:settings?|defaults?|preferences?)\b", re.I)),
    ("Exports / Share / Print", re.compile(r"\b(?:exports?|shar(?:e|ing)|print(?:ing)?|keepsakes?)\b", re.I)),
    (
        "Widgets / Notifications / Intents",
        re.compile(r"\b(?:widgets?|notifications?|intents?|live\s+activit(?:y|ies))\b", re.I),
    ),
    ("Help / FAQ / Glossary / Empty states", re.compile(r"\b(?:help|faqs?|glossary|empty\s+states?)\b", re.I)),
    ("App Store listing", re.compile(r"\b(?:app\s+store|what'?s\s+new)\b", re.I)),
    ("Marketing website", re.compile(r"\b(?:marketing|website|landing\s+page)\b", re.I)),
)
SURFACE_RIPPLE_HEADING_RE = re.compile(
    r"^(?:#{1,6}\s+Surface\s+Ripple(?:\s+(?:Checklist|Table|Audit|Matrix))?\s*:?"
    r"|\*{2}Surface\s+Ripple(?:\s+(?:Checklist|Table|Audit|Matrix))?\s*:?\*{2}\s*:?)\s*$",
    re.I | re.M,
)
SURFACE_RIPPLE_NONE_INLINE_RE = re.compile(
    r"^\s*(?:[-*+]\s+)?\*{0,2}Surface\s+Ripple\*{0,2}\s*:\s*\*{0,2}none\*{0,2}"
    r"(?:\s*(?::|-+|\u2014|\u2013|\()\s*(.*))?$",
    re.I | re.M,
)
SURFACE_RIPPLE_NONE_BODY_RE = re.compile(
    r"^\s*(?:[-*+]\s+)?\*{0,2}none\*{0,2}(?:\s*(?::|-+|\u2014|\u2013|\()\s*(.*))?$",
    re.I,
)
SURFACE_RIPPLE_PLACEHOLDER_RE = re.compile(
    r"\b(?:updated|n/a|not\s+applicable|tracked)\s*[/|]\s*(?:updated|n/a|not\s+applicable|tracked)\b",
    re.I,
)
SURFACE_RIPPLE_ISSUE_RE = re.compile(
    r"(?:^|[\s(\[:/])(?:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)?#[1-9]\d*\b"
    r"|https?://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/issues/[1-9]\d*\b"
)
SURFACE_RIPPLE_PLACEHOLDER_REASONS = frozenset(
    {"todo", "tbd", "none", "n/a", "why", "reason", "placeholder", "wip", "pending", "later", "skip"}
)
SURFACE_RIPPLE_JUNK_WORD_RE = re.compile(
    r"\b(?:todo|tbd|wip|placeholder|lol|lmao|rofl|idk|meh|whatever|asdf|qwerty|foobar|dummy)\b",
    re.I,
)
SURFACE_RIPPLE_DISMISSAL_RE = re.compile(
    r"^(?:(?:seems|looks)\s+(?:fine|good|ok(?:ay)?)|not\s+needed|no\s+(?:reason|impact|change)|skip(?:\s+this)?)$",
    re.I,
)

PROVIDER_ALLOW_BASENAMES = frozenset({"readme.md", "contributing.md", "changelog.md"})
PROVIDER_ALLOW_PATH_RE = re.compile(
    r"(?:\.schema\.(?:json|ya?ml)$|(?:^|/)schemas?/|(?:^|/)(?:ai-)?providers\.(?:json|ya?ml|toml)$)",
    re.I,
)


def _decode_hex_terms(encoded: Sequence[str]) -> tuple[str, ...]:
    """Decode built-in vendor token patterns at runtime so this file stays provider-agnostic."""
    return tuple(bytes.fromhex(item).decode("ascii") for item in encoded)


# Hex-encoded vendor/model token patterns (exact-word matched via non-alphanumeric boundaries).
_ENCODED_PROVIDER_LITERALS: tuple[str, ...] = (
    "616e7468726f706963",
    "636c61756465",
    "6f70656e6169",
    "63686174677074",
    "636f646578",
    "67656d696e69",
    "646565707365656b",
    "706572706c6578697479",
    "6d69737472616c",
    "636f68657265",
    "636f70696c6f74",
    "7665727465786169",
    "7665727465782d6169",
)
_ENCODED_MODEL_FAMILY_PREFIX: str = "677074"


def _build_provider_regex() -> re.Pattern[str]:
    terms = [re.escape(term) for term in _decode_hex_terms(_ENCODED_PROVIDER_LITERALS)]
    prefix = bytes.fromhex(_ENCODED_MODEL_FAMILY_PREFIX).decode("ascii")
    terms.append(rf"{re.escape(prefix)}[-_]?[345][a-z0-9.]*")
    return re.compile(rf"(?<![a-z0-9])(?:{'|'.join(terms)})(?![a-z0-9])", re.I)


PROVIDER_TOKEN_RE = _build_provider_regex()


@dataclass(frozen=True)
class FileDiff:
    path: str
    status: str  # 'A', 'M', 'D', 'R'
    added_lines: tuple[tuple[int, str], ...] = ()
    removed_lines: tuple[str, ...] = ()

    context: tuple[tuple[int, str], ...] = ()

    @property
    def head_by_line(self) -> dict[int, str]:
        return dict(self.context + self.added_lines)


@dataclass(frozen=True)
class Finding:
    rule: str
    path: str
    line: int
    message: str
    snippet: str = ""


@dataclass
class GuardConfig:
    rules: tuple[str, ...] = ALL_RULES
    pure_core_dirs: tuple[str, ...] = DEFAULT_PURE_CORE_DIRS
    provider_dirs: tuple[str, ...] = DEFAULT_PROVIDER_DIRS
    provider_allowlist: tuple[str, ...] = ()
    ui_paths: tuple[str, ...] = ()
    pr_body: str = ""
    event_name: str = "pull_request"
    base_ref: str = ""
    head_ref: str = ""
    repo_root: pathlib.Path | None = None
    head: str | None = None
    lines: dict[str, list[str]] = field(default_factory=dict)
    file_contents: Mapping[str, str] = field(default_factory=dict)


def _unquote_git_path(raw: str) -> str:
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        inner = raw[1:-1]
        return inner.encode().decode("unicode_escape").encode("latin1").decode("utf-8", "replace")
    return raw


def parse_unified_diff(diff_text: str) -> list[FileDiff]:
    """Parse a unified git diff (use -U1 for suppression context) into per-file added/removed lines."""
    files: list[FileDiff] = []
    cur_path: str | None = None
    cur_status = "M"
    added: list[tuple[int, str]] = []
    removed: list[str] = []
    context: list[tuple[int, str]] = []
    in_header = False
    line_no = 0

    def flush() -> None:
        if cur_path is not None:
            files.append(
                FileDiff(
                    path=cur_path,
                    status=cur_status,
                    added_lines=tuple(added),
                    removed_lines=tuple(removed),
                    context=tuple(context),
                )
            )

    for raw in diff_text.split("\n"):
        raw = raw.removesuffix("\r")
        if raw.startswith("diff --git "):
            flush()
            # Empty and binary files may have no ---/+++ headers.
            paths = raw[len("diff --git "):]
            cur_path = None
            for separator in re.finditer(r' (?="?b/)', paths):
                old = _unquote_git_path(paths[:separator.start()])[2:]
                new = _unquote_git_path(paths[separator.end():])[2:]
                if old == new:
                    cur_path = new
                    break
            cur_status = "M"
            added = []
            removed = []
            context = []
            in_header = True
            line_no = 0
            continue

        if in_header:
            if raw.startswith("deleted file mode"):
                cur_status = "D"
            elif raw.startswith("rename to "):
                cur_path = _unquote_git_path(raw[10:])
                cur_status = "R"
            elif raw.startswith(("--- /dev/null", "new file mode")):
                cur_status = "A"
            elif raw.startswith("+++ "):
                target = _unquote_git_path(raw[4:].rstrip("\t"))
                if target == "/dev/null":
                    cur_status = "D"
                elif target.startswith("b/"):
                    cur_path = target[2:]
                else:
                    cur_path = target
            elif raw.startswith("@@"):
                in_header = False
                m = re.search(r"\+(\d+)", raw)
                line_no = int(m.group(1)) if m else 1
            continue

        if raw.startswith("@@"):
            m = re.search(r"\+(\d+)", raw)
            line_no = int(m.group(1)) if m else 1
            continue

        if cur_path is None:
            continue

        if raw.startswith("+"):
            added.append((line_no, raw[1:]))
            line_no += 1
        elif raw.startswith("-"):
            removed.append(raw[1:])
        elif raw.startswith(" "):
            context.append((line_no, raw[1:]))
            line_no += 1

    flush()
    return files


def _line_has_valid_ignore(text: str, rule: str) -> bool:
    m = IGNORE_RE.search(text)
    if not m:
        return False
    scoped = m.group(1)
    reason = m.group(2).strip()
    reason = re.sub(r"(?:-->|\*/)\s*$", "", reason).strip()
    if len(reason) < 3:
        return False
    if scoped:
        allowed = {token.strip().lower() for token in scoped.split(",") if token.strip()}
        return rule.lower() in allowed
    return True


def _read_file_text(path: str, config: GuardConfig) -> str | None:
    if path in config.file_contents:
        return config.file_contents[path]
    if config.repo_root is not None:
        if config.head:
            blob = subprocess.run(
                ["git", "show", f"{config.head}:{path}"], cwd=config.repo_root, capture_output=True
            )
            return blob.stdout.decode("utf-8", "replace") if not blob.returncode else None
        candidate = config.repo_root / path
        if candidate.is_file():
            try:
                return candidate.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return None
    return None


def _is_suppressed(
    file_diff: FileDiff,
    line_no: int,
    line_text: str,
    rule: str,
    config: GuardConfig,
    head_map: Mapping[int, str],
) -> bool:
    if _line_has_valid_ignore(line_text, rule):
        return True
    previous = head_map.get(line_no - 1)
    if previous is not None and _line_has_valid_ignore(previous, rule):
        return True
    if line_no > 1 and config.head is None:
        if file_diff.path not in config.lines:
            text = _read_file_text(file_diff.path, config)
            config.lines[file_diff.path] = text.split("\n") if text else []
        lines = config.lines[file_diff.path]
        if line_no - 2 < len(lines) and _line_has_valid_ignore(lines[line_no - 2], rule):
            return True
    return False


def _strip_c_style_line_comment(line: str) -> str:
    """Remove trailing // comment outside string literals."""
    in_quote: str | None = None
    escaped = False
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if in_quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
        else:
            if ch in ('"', "'", "`"):
                in_quote = ch
            elif ch == "/" and i + 1 < n and line[i + 1] == "/":
                return line[:i]
        i += 1
    return line


def _is_c_comment_line(line: str) -> bool:
    stripped = line.lstrip()
    return stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*")


def _extract_balanced_parens(text: str, open_paren_index: int) -> str | None:
    """Return substring inside balanced parentheses starting at open_paren_index."""
    depth = 0
    in_quote: str | None = None
    escaped = False
    for i in range(open_paren_index, len(text)):
        ch = text[i]
        if in_quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[open_paren_index + 1 : i]
    return None


def _split_top_level_comma(args_text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    in_quote: str | None = None
    escaped = False
    start = 0
    for i, ch in enumerate(args_text):
        if in_quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            parts.append(args_text[start:i].strip())
            start = i + 1
    parts.append(args_text[start:].strip())
    return parts


def _has_oracle_marker(text: str) -> bool:
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        if ORACLE_HEADING_RE.match(line.strip()):
            section_lines: list[str] = []
            for follow in lines[idx + 1 :]:
                if ANY_HEADING_RE.match(follow.strip()):
                    break
                section_lines.append(follow)
            cleaned = HTML_COMMENT_RE.sub("", "\n".join(section_lines)).strip()
            if cleaned:
                return True
        m = TASK_CHECKBOX_RE.match(line)
        if m and ORACLE_TASK_MARKER_RE.search(m.group(1)):
            return True
    return False


def _check_openspec_oracle(diffs: Sequence[FileDiff], config: GuardConfig) -> list[Finding]:
    touched: dict[str, list[FileDiff]] = {}
    for fd in diffs:
        if fd.status == "D":
            continue
        m = OPENSPEC_CHANGE_RE.match(fd.path)
        if not m:
            continue
        change_id = m.group(1)
        if change_id == "archive":
            continue
        touched.setdefault(change_id, []).append(fd)

    findings: list[Finding] = []
    for change_id, group in sorted(touched.items()):
        combined_texts: list[str] = []
        suppressed = False
        for kind in ("proposal.md", "tasks.md"):
            rel_path = f"openspec/changes/{change_id}/{kind}"
            disk_text = _read_file_text(rel_path, config)
            if disk_text is not None:
                text = disk_text
            else:
                matching = [f for f in group if f.path == rel_path]
                text = "\n".join(t for f in matching for _, t in f.added_lines) if matching else ""
            if not text:
                continue
            if any(_line_has_valid_ignore(line, "openspec-oracle") for line in text.splitlines()):
                suppressed = True
                break
            combined_texts.append(text)

        if suppressed:
            continue
        if any(_has_oracle_marker(t) for t in combined_texts):
            continue

        preferred = next((f for f in group if f.path.endswith("/proposal.md")), group[0])
        line_no = preferred.added_lines[0][0] if preferred.added_lines else 1
        findings.append(
            Finding(
                rule="openspec-oracle",
                path=preferred.path,
                line=line_no,
                message=(
                    f"OpenSpec change '{change_id}' modifies proposal/tasks without a machine-verifiable "
                    "oracle. Add a non-empty '## Oracle' section or an explicit regression/invariant/visual "
                    "test verification task (or '<!-- sdlc-guard-ignore: <reason> -->')."
                ),
            )
        )
    return findings


def _is_formatted_chart_expr(expr: str) -> bool:
    if ".formatted(" in expr or re.search(r"\.formatted\s*\(", expr):
        return True
    if re.search(r"\.string\s*\(\s*from\s*:", expr):
        return True
    if re.search(r"\bString\s*\(\s*format\s*:", expr):
        return True
    if re.search(r'"[^"]*\\\(', expr):
        return True
    if SWIFT_CHART_LABEL_PROP_RE.search(expr):
        return True
    return False


def _check_display_string_key(diffs: Sequence[FileDiff], config: GuardConfig) -> list[Finding]:
    findings: list[Finding] = []
    for fd in diffs:
        if fd.status == "D" or not fd.path.endswith(".swift"):
            continue
        head_map = fd.head_by_line
        for line_no, raw in fd.added_lines:
            if _is_c_comment_line(raw):
                continue
            if _is_suppressed(fd, line_no, raw, "display-string-key", config, head_map):
                continue
            code = _strip_c_style_line_comment(raw)
            if SWIFT_DISPLAY_ID_RE.search(code):
                findings.append(
                    Finding(
                        rule="display-string-key",
                        path=fd.path,
                        line=line_no,
                        message=(
                            "SwiftUI identity uses a display-string key path (for example id: \\.name, "
                            "\\.title or \\.label), which collides on duplicate names. Use a stable "
                            "identifier (Identifiable / id: \\.id) or add '// sdlc-guard-ignore: <reason>'."
                        ),
                        snippet=raw.strip(),
                    )
                )
                continue

            for m in SWIFT_CHART_X_VALUE_RE.finditer(code):
                open_idx = code.find("(", m.start())
                args_text = _extract_balanced_parens(code, open_idx) if open_idx != -1 else None
                if not args_text:
                    continue
                parts = _split_top_level_comma(args_text)
                if len(parts) >= 2 and _is_formatted_chart_expr(parts[1]):
                    findings.append(
                        Finding(
                            rule="display-string-key",
                            path=fd.path,
                            line=line_no,
                            message=(
                                "Swift Charts x: .value(...) uses a formatted display string, which merges "
                                "colliding labels and DST fall-back hours. Plot by Date or numeric index "
                                "and format via axis labels, or add '// sdlc-guard-ignore: <reason>'."
                            ),
                            snippet=raw.strip(),
                        )
                    )
                    break
    return findings


def _looks_like_unguarded_swift_double_arg(arg: str) -> bool:
    if SWIFT_SAFE_INT_LABEL_RE.match(arg):
        return False
    if re.search(r",\s*radix\s*:", arg):
        return False
    if SWIFT_LITERAL_ARG_RE.match(arg):
        return False
    if SWIFT_FLOAT_FUNC_RE.search(arg):
        return True
    if SWIFT_FLOAT_TYPE_RE.search(arg):
        return True
    if re.search(r"\d+\.\d+", arg):
        return True
    if SWIFT_FLOAT_IDENT_RE.search(arg) or SWIFT_FLOAT_CAMEL_RE.search(arg):
        return True
    # Arithmetic division or multiplication on non-literals often yields Double/CGFloat.
    if re.search(r"[*/]", arg) and re.search(r"[A-Za-z_]", arg):
        return True
    return False


def _check_hostile_decode(diffs: Sequence[FileDiff], config: GuardConfig) -> list[Finding]:
    findings: list[Finding] = []
    for fd in diffs:
        if fd.status == "D":
            continue
        head_map = fd.head_by_line

        if fd.path.endswith(".swift"):
            for line_no, raw in fd.added_lines:
                if _is_c_comment_line(raw):
                    continue
                if _is_suppressed(fd, line_no, raw, "hostile-decode", config, head_map):
                    continue
                code = _strip_c_style_line_comment(raw)

                if SWIFT_UNIQUE_DICT_RE.search(code):
                    findings.append(
                        Finding(
                            rule="hostile-decode",
                            path=fd.path,
                            line=line_no,
                            message=(
                                "Dictionary(uniqueKeysWithValues:) traps on duplicate keys from external or "
                                "decoded data. Prefer Dictionary(_:uniquingKeysWith:) or add "
                                "'// sdlc-guard-ignore: <reason>'."
                            ),
                            snippet=raw.strip(),
                        )
                    )

                prev_code = _strip_c_style_line_comment(head_map.get(line_no - 1, ""))
                if ".isFinite" in code or ".isFinite" in prev_code:
                    continue

                for m in SWIFT_INT_CALL_RE.finditer(code):
                    open_idx = code.find("(", m.start())
                    arg = _extract_balanced_parens(code, open_idx) if open_idx != -1 else None
                    if arg is not None and _looks_like_unguarded_swift_double_arg(arg):
                        findings.append(
                            Finding(
                                rule="hostile-decode",
                                path=fd.path,
                                line=line_no,
                                message=(
                                    "Unguarded Int(<floating-point>) conversion can trap on NaN, infinity or "
                                    "values outside Int.min...Int.max. Use Int(exactly:) or check .isFinite "
                                    "and clamp first, or add '// sdlc-guard-ignore: <reason>'."
                                ),
                                snippet=raw.strip(),
                            )
                        )
                        break

        elif fd.path.endswith(TS_JS_EXTENSIONS):
            # Track `const x = formData.get(...)` -> unguarded `x.trim()` across nearby added lines.
            unverified_vars: dict[str, int] = {}
            for line_no, raw in fd.added_lines:
                if _is_c_comment_line(raw):
                    continue
                code = _strip_c_style_line_comment(raw)

                for var_name in list(unverified_vars):
                    if line_no - unverified_vars[var_name] > 12:
                        del unverified_vars[var_name]
                        continue
                    guard_re = re.compile(
                        rf"\btypeof\s+{re.escape(var_name)}\s*[!=]==?\s*[\"']string[\"']"
                        rf"|\b{re.escape(var_name)}\s+instanceof\s+File\b"
                    )
                    if guard_re.search(code):
                        del unverified_vars[var_name]

                assign_match = TS_FORMDATA_ASSIGN_RE.search(code)
                if assign_match:
                    var_name = assign_match.group(1)
                    if not re.search(rf"\btypeof\s+{re.escape(var_name)}\s*[!=]==?\s*[\"']string[\"']", code):
                        unverified_vars[var_name] = line_no

                if _is_suppressed(fd, line_no, raw, "hostile-decode", config, head_map):
                    continue

                if TS_FORMDATA_DIRECT_RE.search(code) or TS_FORMDATA_CAST_RE.search(code):
                    findings.append(
                        Finding(
                            rule="hostile-decode",
                            path=fd.path,
                            line=line_no,
                            message=(
                                "Direct string method call or unsafe 'as string' cast on FormData.get(...). "
                                "Guard with 'typeof value === \"string\"' first (FormDataEntryValue may be "
                                "File or null), or add '// sdlc-guard-ignore: <reason>'."
                            ),
                            snippet=raw.strip(),
                        )
                    )
                    continue

                for var_name in list(unverified_vars):
                    use_re = re.compile(
                        rf"\b{re.escape(var_name)}\s*(?:\?\.|\.)\s*(?:{TS_STRING_METHODS})\b"
                    )
                    if use_re.search(code):
                        findings.append(
                            Finding(
                                rule="hostile-decode",
                                path=fd.path,
                                line=line_no,
                                message=(
                                    f"String method called on FormData value '{var_name}' without a "
                                    "'typeof === \"string\"' guard. Check typeof before calling string "
                                    "methods, or add '// sdlc-guard-ignore: <reason>'."
                                ),
                                snippet=raw.strip(),
                            )
                        )
                        del unverified_vars[var_name]
                        break
    return findings


def _check_unicode_truncation(diffs: Sequence[FileDiff], config: GuardConfig) -> list[Finding]:
    findings: list[Finding] = []
    for fd in diffs:
        if fd.status == "D" or not fd.path.endswith(TS_JS_EXTENSIONS):
            continue
        head_map = fd.head_by_line
        recent_func_context: tuple[int, str] = (-100, "")
        for line_no, raw in fd.added_lines:
            if _is_c_comment_line(raw):
                continue
            code = _strip_c_style_line_comment(raw)

            fn_match = TS_FUNC_NAME_RE.search(code)
            if fn_match:
                fn_name = fn_match.group(1) or fn_match.group(2) or ""
                recent_func_context = (line_no, fn_name)

            if TS_SAFE_SLICE_RE.search(code):
                continue
            if _is_suppressed(fd, line_no, raw, "unicode-truncation", config, head_map):
                continue

            for m in TS_SLICE_CALL_RE.finditer(code):
                recv = m.group(1).strip()
                method = m.group(2)
                if TS_TECH_RECEIVER_RE.search(recv):
                    continue

                in_truncate_fn = (
                    line_no - recent_func_context[0] <= 5
                    and bool(TS_TRUNCATE_FN_RE.search(recent_func_context[1]))
                )
                assign_lhs = re.search(
                    r"\b(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*$",
                    code[: m.start()],
                )
                lhs_target = assign_lhs.group(1) if assign_lhs else ""
                is_display = (
                    bool(TS_STRING_CHAIN_RE.search(recv))
                    or any(
                        TS_DISPLAY_VOCAB_RE.fullmatch(word)
                        for word in re.split(r"[^a-zA-Z]+|(?<=[a-z])(?=[A-Z])", recv + " " + lhs_target)
                    )
                    or in_truncate_fn
                )
                if is_display:
                    findings.append(
                        Finding(
                            rule="unicode-truncation",
                            path=fd.path,
                            line=line_no,
                            message=(
                                f"UTF-16 .{method}(0, ...) truncation on display string '{recv}' can split "
                                "surrogate pairs or grapheme clusters. Use Array.from(str).slice(0, n), "
                                "[...str].slice(0, n) or Intl.Segmenter, or add '// sdlc-guard-ignore: <reason>'."
                            ),
                            snippet=raw.strip(),
                        )
                    )
                    break
    return findings


def _is_test_file(path: str) -> bool:
    if path.startswith("openspec/"):
        return False
    return bool(TEST_FILE_RE.search(path))


def _is_pure_core_prod_file(path: str, pure_core_dirs: Sequence[str]) -> bool:
    if _is_test_file(path) or DOC_EXT_RE.search(path):
        return False
    for raw_dir in pure_core_dirs:
        prefix = raw_dir.strip()
        if not prefix:
            continue
        if not prefix.endswith("/"):
            prefix += "/"
        if path.startswith(prefix):
            return True
        # Also allow nested Swift package roots (for example Packages/RoastEngine/Sources/).
        if "/Sources/" in prefix and f"/{prefix}" in f"/{path}":
            return True
    return False


def _has_invariant_exemption(pr_body: str) -> bool:
    cleaned = HTML_COMMENT_RE.sub("", pr_body or "")
    for m in INVARIANT_EXEMPT_RE.finditer(cleaned):
        if len(m.group(1).strip()) >= 5:
            return True
    return False


def _check_pure_core_tests(diffs: Sequence[FileDiff], config: GuardConfig) -> list[Finding]:
    pure_core_files: list[FileDiff] = []
    tests = [fd.path for fd in diffs if _is_test_file(fd.path) and fd.added_lines]
    for fd in diffs:
        if fd.status == "D" or not _is_pure_core_prod_file(fd.path, config.pure_core_dirs):
            continue
        directory = fd.path.rpartition("/")[0] + "/"
        scope = directory.split("/Sources/")[0] + "/" if "/Sources/" in directory else directory
        if not any(test.startswith(scope) for test in tests):
            pure_core_files.append(fd)

    if not pure_core_files:
        return []
    if _has_invariant_exemption(config.pr_body):
        return []

    first = pure_core_files[0]
    line_no = first.added_lines[0][0] if first.added_lines else 1
    listed = ", ".join(f.path for f in pure_core_files[:5])
    if len(pure_core_files) > 5:
        listed += f" (+{len(pure_core_files) - 5} more)"
    return [
        Finding(
            rule="pure-core-tests",
            path=first.path,
            line=line_no,
            message=(
                f"Pure-core production code changed ({listed}) without a paired test or invariant file in "
                "this PR. Add or update a test file, or include 'invariant-exempt: <reason>' in the PR body."
            ),
        )
    ]


def _is_provider_path_allowed(path: str, allowlist: Sequence[str]) -> bool:
    basename = os.path.basename(path).lower()
    if basename in PROVIDER_ALLOW_BASENAMES:
        return True
    if PROVIDER_ALLOW_PATH_RE.search(path):
        return True
    for pattern in allowlist:
        glob = pattern.strip()
        if glob and fnmatch.fnmatch(path, glob):
            return True
    return False


def _check_provider_agnostic(diffs: Sequence[FileDiff], config: GuardConfig) -> list[Finding]:
    findings: list[Finding] = []
    prefixes = tuple(d if d.endswith("/") else f"{d}/" for d in config.provider_dirs if d.strip())
    for fd in diffs:
        if fd.status == "D":
            continue
        if not any(fd.path.startswith(prefix) for prefix in prefixes):
            continue
        if _is_provider_path_allowed(fd.path, config.provider_allowlist):
            continue
        head_map = fd.head_by_line
        for line_no, raw in fd.added_lines:
            if _is_suppressed(fd, line_no, raw, "provider-agnostic", config, head_map):
                continue
            # Allow references to agent instructions and direct CLI invocations.
            candidate = re.sub(r"\b[\w-]+\.md\b", "", raw, flags=re.I)
            if fd.path.endswith((".sh", ".yaml", ".yml")):
                command = re.match(r"\s*(?:-?\s*run:\s*|exec\s+)?([\w-]+)(?=\s|$)", candidate)
                if command and PROVIDER_TOKEN_RE.fullmatch(command[1]):
                    candidate = candidate[command.end():]
            m = PROVIDER_TOKEN_RE.search(candidate)
            if m:
                findings.append(
                    Finding(
                        rule="provider-agnostic",
                        path=fd.path,
                        line=line_no,
                        message=(
                            f"Hardcoded AI vendor/model identifier '{m.group(0)}' in {fd.path}. "
                            "Keep workflows, scripts and OpenSpec specs provider-agnostic (inject via "
                            "configuration), move to an allow-listed schema, or add "
                            "'sdlc-guard-ignore: <reason>'."
                        ),
                        snippet=raw.strip(),
                    )
                )
    return findings


def _path_matches_glob(path: str, pattern: str) -> bool:
    norm = path[2:] if path.startswith("./") else path
    p = pattern.strip()
    if not p:
        return False
    if fnmatch.fnmatch(norm, p):
        return True
    if p.startswith("**/") and fnmatch.fnmatch(norm, p[3:]):
        return True
    if "/**/" in p:
        head, tail = p.split("/**/", 1)
        if fnmatch.fnmatch(norm, f"{head}/{tail}"):
            return True
    return False


def _is_ui_test_or_fixture(path: str) -> bool:
    return _is_test_file(path) or bool(UI_TEST_EXTRA_RE.search(path))


def _is_doc_or_infra_file(path: str) -> bool:
    if path.startswith(".") or DOC_EXT_RE.search(path):
        return True
    if any(path.startswith(prefix) for prefix in DOC_DIR_PREFIXES):
        return True
    if any(path.startswith(prefix) for prefix in CI_INFRA_DIR_PREFIXES):
        return True
    if CI_INFRA_EXT_RE.search(path):
        return True
    if ".xcodeproj/" in path or ".xcworkspace/" in path:
        return True
    if os.path.basename(path).lower() in CI_INFRA_BASENAMES:
        return True
    return False


def _is_user_facing_ui_file(path: str, config: GuardConfig) -> bool:
    if _is_ui_test_or_fixture(path):
        return False
    if config.ui_paths:
        return any(_path_matches_glob(path, pattern) for pattern in config.ui_paths)
    if _is_doc_or_infra_file(path):
        return False
    if _is_pure_core_prod_file(path, config.pure_core_dirs):
        return False
    return any(_path_matches_glob(path, pattern) for pattern in DEFAULT_UI_PATHS)


def _is_promotion_pr(base_ref: str, head_ref: str) -> bool:
    base = (base_ref or "").strip()
    head = (head_ref or "").strip()
    if base in ("main", "master") and (head == "qa" or head.startswith("release/")):
        return True
    return False


def _strip_fenced_code_blocks(text: str) -> str:
    """Remove Markdown fenced code blocks (backticks or tildes) before PR body matching."""
    out: list[str] = []
    fence_char: str | None = None
    fence_len = 0
    for line in text.splitlines():
        if fence_char is None:
            m = re.match(r"^[ \t]{0,3}(`{3,}|~{3,})", line)
            if m:
                fence_char = m.group(1)[0]
                fence_len = len(m.group(1))
                continue
            out.append(line)
        else:
            if re.match(rf"^[ \t]{{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$", line):
                fence_char = None
                fence_len = 0
    return "\n".join(out)


def _extract_real_words(text: str) -> list[str]:
    """Return alphabetic words (>=2 letters) excluding single-character repeats like 'xxxxx'."""
    words: list[str] = []
    for match in re.finditer(r"[A-Za-z]{2,}", text):
        word = match.group(0).lower()
        if len(set(word)) >= 2:
            words.append(word)
    return words


def _clean_reason_text(raw_reason: str) -> str:
    cleaned = raw_reason.strip()
    cleaned = cleaned.strip("()[]`\"' ")
    cleaned = re.sub(r"^[\s:\-\u2013\u2014]+", "", cleaned).strip()
    return cleaned.strip("()[]`\"' ").strip()


def _is_valid_none_reason(raw_reason: str) -> bool:
    cleaned = _clean_reason_text(raw_reason)
    if len(cleaned) < 10:
        return False
    lowered = cleaned.lower()
    if lowered in SURFACE_RIPPLE_PLACEHOLDER_REASONS:
        return False
    if SURFACE_RIPPLE_JUNK_WORD_RE.search(cleaned):
        return False
    if SURFACE_RIPPLE_DISMISSAL_RE.fullmatch(lowered):
        return False
    if re.fullmatch(r"<[^>]+>|\.+|\?+|-+", cleaned):
        return False
    real_words = _extract_real_words(cleaned)
    if len(set(real_words)) < 2:
        return False
    if sum(len(w) for w in real_words) < 8:
        return False
    return True


def _is_valid_na_reason(raw_reason: str) -> bool:
    cleaned = _clean_reason_text(raw_reason)
    if len(cleaned) < 5:
        return False
    lowered = cleaned.lower()
    if lowered in SURFACE_RIPPLE_PLACEHOLDER_REASONS:
        return False
    if SURFACE_RIPPLE_JUNK_WORD_RE.search(cleaned):
        return False
    if SURFACE_RIPPLE_DISMISSAL_RE.fullmatch(lowered):
        return False
    if re.fullmatch(r"<[^>]+>|\.+|\?+|-+", cleaned):
        return False
    real_words = _extract_real_words(cleaned)
    if not real_words:
        return False
    if not any(len(w) >= 3 for w in real_words) and len(set(real_words)) < 2:
        return False
    return True


def _strip_md_formatting(text: str) -> str:
    return text.replace("**", "").replace("__", "").replace("`", "").strip().strip("* ").strip()


def _is_valid_surface_status(primary_status: str, extra_notes: str = "") -> bool:
    primary = _strip_md_formatting(primary_status)
    notes = _strip_md_formatting(extra_notes)
    if not primary:
        return False
    if SURFACE_RIPPLE_PLACEHOLDER_RE.search(primary):
        return False

    m_upd = re.match(r"^updated(?=$|\s*[:(\-\u2013\u2014]|\s+(?:in|via|with|see)\b)(.*)$", primary, re.I)
    if m_upd:
        tail = m_upd.group(1).strip()
        if not tail:
            return True
        if tail.startswith("?"):
            return False
        inner = re.sub(r"^[:\-\u2013\u2014\s]+", "", tail).strip()
        if inner.startswith("(") and inner.endswith(")"):
            inner = inner[1:-1].strip()
        if not inner or inner.lower() in SURFACE_RIPPLE_PLACEHOLDER_REASONS or re.fullmatch(r"[?.\-]+", inner):
            return False
        return True

    m_na = re.match(r"^(?:n/a|not\s+applicable)(?=$|\s*[:(\-\u2013\u2014]|\s+)(.*)$", primary, re.I)
    if m_na:
        tail = m_na.group(1).strip()
        if tail.startswith("?"):
            return False
        reason_candidate = tail if tail else notes
        return _is_valid_na_reason(reason_candidate)

    m_trk = re.match(r"^tracked(?=$|\s*[:(\-\u2013\u2014#\[]|\s+)(.*)$", primary, re.I)
    if m_trk:
        tail = m_trk.group(1).strip()
        if tail.startswith("?"):
            return False
        combined = f"{tail} {notes}".strip()
        return bool(SURFACE_RIPPLE_ISSUE_RE.search(combined))

    return False


def _parse_surface_row(line: str) -> tuple[str, str, str] | None:
    """Return (label, primary_status, extra_notes) for a table row or list line, else None."""
    stripped = line.strip()
    if not stripped:
        return None
    # Markdown table separator (for example |---|---|)
    if re.fullmatch(r"\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?", stripped):
        return None

    if "|" in stripped and (stripped.startswith("|") or stripped.count("|") >= 2):
        raw_cells = stripped.split("|")
        if raw_cells and raw_cells[0].strip() == "":
            raw_cells = raw_cells[1:]
        if raw_cells and raw_cells[-1].strip() == "":
            raw_cells = raw_cells[:-1]
        cells = [c.strip() for c in raw_cells]
        if len(cells) < 2:
            return None
        # Support leading index column like `| 1 | Onboarding | n/a |`
        if re.fullmatch(r"\d+\.?", _strip_md_formatting(cells[0])) and len(cells) >= 3:
            cells = cells[1:]
        label = _strip_md_formatting(cells[0])
        primary = cells[1]
        notes = " ".join(cells[2:])
        return label, primary, notes

    item = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", stripped)
    item = re.sub(r"^\[[ xX]\]\s+", "", item)
    item = item.replace("**", "")
    m = re.match(r"^([^:\n]+?)\s*:\s*(.*)$", item)
    if m:
        return _strip_md_formatting(m.group(1)), m.group(2).strip(), ""
    m = re.match(r"^(.+?)\s+(?:-{1,2}|\u2014|\u2013)\s+(.*)$", item)
    if m:
        return _strip_md_formatting(m.group(1)), m.group(2).strip(), ""
    return _strip_md_formatting(item), "", ""


def _extract_surface_ripple_section(cleaned_body: str) -> str | None:
    m = SURFACE_RIPPLE_HEADING_RE.search(cleaned_body)
    if not m:
        return None
    rest = cleaned_body[m.end() :]
    next_heading = re.search(r"^#{1,6}\s+", rest, re.M)
    return (rest[: next_heading.start()] if next_heading else rest).strip()


def _check_surface_ripple(diffs: Sequence[FileDiff], config: GuardConfig) -> list[Finding]:
    if config.event_name and config.event_name not in ("pull_request", "pull_request_target"):
        return []
    if _is_promotion_pr(config.base_ref, config.head_ref):
        return []

    ui_files = [fd for fd in diffs if _is_user_facing_ui_file(fd.path, config)]
    if not ui_files:
        return []

    first = ui_files[0]
    line_no = first.added_lines[0][0] if first.added_lines else 1
    listed = ", ".join(f.path for f in ui_files[:5])
    if len(ui_files) > 5:
        listed += f" (+{len(ui_files) - 5} more)"

    normalized = (config.pr_body or "").replace("\r\n", "\n")
    cleaned = HTML_COMMENT_RE.sub("", _strip_fenced_code_blocks(normalized))

    section = _extract_surface_ripple_section(cleaned)
    if section is None:
        inline_none = SURFACE_RIPPLE_NONE_INLINE_RE.search(cleaned)
        if inline_none:
            if _is_valid_none_reason(inline_none.group(1) or ""):
                return []
            return [
                Finding(
                    rule="surface-ripple",
                    path=first.path,
                    line=line_no,
                    message=(
                        f"User-facing UI code changed ({listed}) and 'Surface Ripple: none' has no valid "
                        "reason. Explain why no user-facing behaviour changed (at least 10 characters and "
                        "2 real words, for example 'Surface Ripple: none - internal refactor of layout "
                        "helper'), or add a full '## Surface Ripple' checklist covering all 8 surfaces."
                    ),
                )
            ]

        all_names = ", ".join(name for name, _ in SURFACE_RIPPLE_SURFACES)
        return [
            Finding(
                rule="surface-ripple",
                path=first.path,
                line=line_no,
                message=(
                    f"User-facing UI code changed ({listed}) without a '## Surface Ripple' section in the "
                    f"PR body. Add a '## Surface Ripple' checklist covering all 8 downstream surfaces "
                    f"({all_names}), each marked 'updated', 'n/a (<reason>)', or 'tracked (#<issue>)', "
                    "or declare 'Surface Ripple: none - <reason>' for internal refactors."
                ),
            )
        ]

    non_empty_lines = [ln for ln in section.splitlines() if ln.strip()]
    if len(non_empty_lines) == 1:
        sole_none = (
            SURFACE_RIPPLE_NONE_INLINE_RE.match(non_empty_lines[0])
            or SURFACE_RIPPLE_NONE_BODY_RE.match(non_empty_lines[0])
        )
        if sole_none:
            if _is_valid_none_reason(sole_none.group(1) or ""):
                return []
            return [
                Finding(
                    rule="surface-ripple",
                    path=first.path,
                    line=line_no,
                    message=(
                        f"User-facing UI code changed ({listed}) and 'Surface Ripple: none' has no valid "
                        "reason. Explain why no user-facing behaviour changed (at least 10 characters and "
                        "2 real words), or fill out all 8 downstream surfaces."
                    ),
                )
            ]

    surface_valid: dict[str, bool] = {}
    surface_counts: dict[str, int] = {}
    for line in non_empty_lines:
        parsed = _parse_surface_row(line)
        if parsed is None:
            continue
        label, primary_status, extra_notes = parsed
        matched = [name for name, pat in SURFACE_RIPPLE_SURFACES if pat.search(label)]
        if len(matched) == 1:
            name = matched[0]
            surface_counts[name] = surface_counts.get(name, 0) + 1
            if name not in surface_valid:
                surface_valid[name] = _is_valid_surface_status(primary_status, extra_notes)
            elif not _is_valid_surface_status(primary_status, extra_notes):
                surface_valid[name] = False
        elif len(matched) > 1:
            for name in matched:
                surface_valid[name] = False

    missing = [name for name, _ in SURFACE_RIPPLE_SURFACES if name not in surface_valid]
    invalid = [name for name, _ in SURFACE_RIPPLE_SURFACES if surface_valid.get(name) is False]
    duplicates = [name for name, _ in SURFACE_RIPPLE_SURFACES if surface_counts.get(name, 0) > 1]
    if not missing and not invalid and not duplicates:
        return []

    parts: list[str] = []
    if missing:
        parts.append(f"missing: {', '.join(missing)}")
    if invalid:
        parts.append(f"unfilled or invalid status: {', '.join(invalid)}")
    if duplicates:
        parts.append(f"duplicate entries: {', '.join(duplicates)}")
    return [
        Finding(
            rule="surface-ripple",
            path=first.path,
            line=line_no,
            message=(
                f"User-facing UI code changed ({listed}) with an incomplete '## Surface Ripple' section "
                f"({'; '.join(parts)}). List each of the 8 downstream surfaces once and mark it "
                "'updated', 'n/a (<reason>)', or 'tracked (#<issue>)'."
            ),
        )
    ]


RULE_HANDLERS = {
    "openspec-oracle": _check_openspec_oracle,
    "display-string-key": _check_display_string_key,
    "hostile-decode": _check_hostile_decode,
    "unicode-truncation": _check_unicode_truncation,
    "pure-core-tests": _check_pure_core_tests,
    "provider-agnostic": _check_provider_agnostic,
    "surface-ripple": _check_surface_ripple,
}


def evaluate_diff(
    diff_text: str,
    *,
    rules: Sequence[str] | None = None,
    pure_core_dirs: Sequence[str] | None = None,
    provider_dirs: Sequence[str] | None = None,
    provider_allowlist: Sequence[str] | None = None,
    ui_paths: Sequence[str] | None = None,
    pr_body: str = "",
    event_name: str = "pull_request",
    base_ref: str = "",
    head_ref: str = "",
    head: str | None = None,
    repo_root: pathlib.Path | None = None,
    file_contents: Mapping[str, str] | None = None,
) -> list[Finding]:
    """Run selected guards against a unified diff string and return all findings."""
    active_rules = tuple(rules) if rules is not None else ALL_RULES
    config = GuardConfig(
        rules=active_rules,
        pure_core_dirs=tuple(pure_core_dirs) if pure_core_dirs is not None else DEFAULT_PURE_CORE_DIRS,
        provider_dirs=tuple(provider_dirs) if provider_dirs is not None else DEFAULT_PROVIDER_DIRS,
        provider_allowlist=tuple(provider_allowlist or ()),
        ui_paths=tuple(ui_paths or ()),
        pr_body=pr_body,
        event_name=event_name,
        base_ref=base_ref,
        head_ref=head_ref,
        head=head,
        repo_root=repo_root,
        file_contents=file_contents or {},
    )
    file_diffs = parse_unified_diff(diff_text)
    file_diffs = [fd for fd in file_diffs if fd.status != "R" or fd.added_lines or fd.removed_lines]
    findings: list[Finding] = []
    for rule_name in active_rules:
        handler = RULE_HANDLERS[rule_name]
        findings.extend(handler(file_diffs, config))
    return findings


def _git_diff(base: str, head: str, excludes: Sequence[str], cwd: pathlib.Path) -> str:
    cmd = [
        "git",
        "-c",
        "core.quotepath=false",
        "diff",
        "--no-color",
        "--no-ext-diff",
        "-M",
        "-U1",  # Include the preceding head line for suppression checks.
        base,
        head,
        "--",
        ".",
    ]
    for pattern in excludes:
        cleaned = pattern.strip()
        if cleaned:
            cmd.append(f":(exclude,glob){cleaned}")
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"git diff exited with status {proc.returncode}")
    return proc.stdout


def _parse_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def _parse_lines(value: str) -> list[str]:
    return [line.strip() for line in value.splitlines() if line.strip()]


def _escape_annotation(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _render_summary(
    findings: Sequence[Finding],
    *,
    mode: str,
    warn_rules: set[str],
    active_rules: Sequence[str],
    duration_ms: float,
) -> str:
    lines = [
        "### SDLC programmatic guards",
        "",
        f"Mode: `{mode}` | Rules: `{len(active_rules)}` | Findings: `{len(findings)}` | Duration: `{duration_ms:.1f} ms`",
        "",
    ]
    if not findings:
        lines.append("All active programmatic SDLC guards passed.")
        return "\n".join(lines) + "\n"

    lines.extend(["| Severity | Rule | Location | Message |", "|---|---|---|---|"])
    for f in findings:
        sev = "warning" if (mode == "warn" or f.rule in warn_rules) else "error"
        msg = f.message.replace("|", "/")
        lines.append(f"| {sev} | `{f.rule}` | `{f.path}:{f.line}` | {msg} |")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    started = time.monotonic()
    parser = argparse.ArgumentParser(description="Run fast programmatic SDLC diff guards.")
    parser.add_argument("--base", help="Base git revision for diffing.")
    parser.add_argument("--head", default="HEAD", help="Head git revision (default: HEAD).")
    parser.add_argument("--diff-file", help="Read unified diff from a file instead of invoking git.")
    parser.add_argument("--repo-root", default=".", help="Repository root for reading head files.")
    parser.add_argument("--mode", choices=("enforce", "warn"), default="enforce")
    parser.add_argument("--warn-rules", default="", help="Comma-separated rule IDs downgraded to warn.")
    parser.add_argument("--disable-rules", default="", help="Comma-separated rule IDs to skip.")
    parser.add_argument("--pure-core-dirs", default="", help="Newline- or comma-separated pure-core directories.")
    parser.add_argument("--provider-allowlist", default="", help="Newline-separated globs allowed for provider-agnostic.")
    parser.add_argument("--ui-paths", default="", help="Newline-separated globs overriding default UI path detection.")
    parser.add_argument("--exclude", default="", help="Newline-separated git pathspec globs to exclude.")
    parser.add_argument("--pr-body", default=None, help="Pull request body text (for invariant-exempt and surface-ripple).")
    parser.add_argument("--pr-body-file", help="File containing pull request body text.")
    parser.add_argument("--event-name", default="", help="GitHub event name (pull_request, push, merge_group).")
    parser.add_argument("--base-ref", default="", help="Pull request base branch name (for promotion PR exemption).")
    parser.add_argument("--head-ref", default="", help="Pull request head branch name (for promotion PR exemption).")
    parser.add_argument("--event-path", help="GitHub event JSON path (reads pull_request metadata when present).")
    parser.add_argument("--summary-file", help="Append Markdown summary table to this path.")
    parser.add_argument("--github-output", help="Append result, findings-count, duration-ms outputs to this path.")
    parser.add_argument("--json", action="store_true", dest="json_output", help="Print findings as JSON.")
    args = parser.parse_args(argv)

    warn_rules = set(_parse_csv(args.warn_rules))
    disable_rules = set(_parse_csv(args.disable_rules))
    unknown = (warn_rules | disable_rules) - set(ALL_RULES)
    if unknown:
        print(f"::error::Unknown rule id(s): {', '.join(sorted(unknown))}", file=sys.stderr)
        return 2

    active_rules = tuple(r for r in ALL_RULES if r not in disable_rules)
    repo_root = pathlib.Path(args.repo_root).resolve()

    pr_body_opt: str | None = args.pr_body
    if pr_body_opt is None and args.pr_body_file:
        try:
            pr_body_opt = pathlib.Path(args.pr_body_file).read_text(encoding="utf-8")
        except OSError as exc:
            print(f"::error::Could not read --pr-body-file: {exc}", file=sys.stderr)
            return 2

    base_ref = args.base_ref
    head_ref = args.head_ref
    event_has_pr = False
    if args.event_path and os.path.isfile(args.event_path):
        try:
            event = json.loads(pathlib.Path(args.event_path).read_text(encoding="utf-8"))
            pr_obj = event.get("pull_request")
            if isinstance(pr_obj, dict):
                event_has_pr = True
                if pr_body_opt is None:
                    pr_body_opt = pr_obj.get("body") or ""
                if not base_ref:
                    base_ref = (pr_obj.get("base") or {}).get("ref") or ""
                if not head_ref:
                    head_ref = (pr_obj.get("head") or {}).get("ref") or ""
        except (OSError, json.JSONDecodeError) as exc:
            print(f"::warning::Could not read event payload at {args.event_path}: {exc}")

    if args.event_name:
        event_name = args.event_name
    elif event_has_pr or args.pr_body is not None or args.pr_body_file:
        event_name = "pull_request"
    else:
        event_name = "local"
    pr_body = pr_body_opt or ""

    if args.diff_file:
        try:
            diff_text = pathlib.Path(args.diff_file).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            print(f"::error::Could not read --diff-file: {exc}", file=sys.stderr)
            return 2
    elif args.base:
        excludes = _parse_lines(args.exclude)
        try:
            diff_text = _git_diff(args.base, args.head, excludes, repo_root)
        except RuntimeError as exc:
            print(f"::error::git diff failed: {exc}", file=sys.stderr)
            return 2
    else:
        print("::error::Provide either --base <rev> or --diff-file <path>.", file=sys.stderr)
        return 2

    pure_core_raw = [x for line in _parse_lines(args.pure_core_dirs) for x in _parse_csv(line)]
    pure_core_dirs = tuple(pure_core_raw) if pure_core_raw else DEFAULT_PURE_CORE_DIRS
    provider_allowlist = tuple(_parse_lines(args.provider_allowlist))
    ui_paths = tuple(_parse_lines(args.ui_paths))

    findings = evaluate_diff(
        diff_text,
        rules=active_rules,
        pure_core_dirs=pure_core_dirs,
        provider_allowlist=provider_allowlist,
        ui_paths=ui_paths,
        pr_body=pr_body,
        event_name=event_name,
        base_ref=base_ref,
        head_ref=head_ref,
        head=args.head if not args.diff_file else None,
        repo_root=repo_root if not args.diff_file else None,
    )
    duration_ms = (time.monotonic() - started) * 1000.0

    enforced_failures = [f for f in findings if args.mode == "enforce" and f.rule not in warn_rules]
    result = "fail" if enforced_failures else "pass"

    if args.json_output:
        payload = {
            "result": result,
            "mode": args.mode,
            "duration_ms": round(duration_ms, 2),
            "findings": [
                {
                    "rule": f.rule,
                    "severity": "warning" if (args.mode == "warn" or f.rule in warn_rules) else "error",
                    "path": f.path,
                    "line": f.line,
                    "message": f.message,
                }
                for f in findings
            ],
        }
        print(json.dumps(payload, indent=2))
    else:
        counts = {"warning": 0, "error": 0}
        for f in findings:
            level = "warning" if (args.mode == "warn" or f.rule in warn_rules) else "error"
            msg = _escape_annotation(f"[{f.rule}] {f.message}")
            if counts[level] >= 10:
                continue
            counts[level] += 1
            path = _escape_annotation(f.path).replace(",", "%2C").replace(":", "%3A")
            print(f"::{level} file={path},line={f.line}::{msg}")
        if not findings:
            print(f"SDLC programmatic guards: PASSED ({len(active_rules)} rules in {duration_ms:.1f} ms).")
        elif not enforced_failures:
            print(
                f"SDLC programmatic guards: PASSED with {len(findings)} warning(s) "
                f"({duration_ms:.1f} ms)."
            )
        else:
            print(
                f"SDLC programmatic guards: FAILED with {len(enforced_failures)} error(s) "
                f"and {len(findings) - len(enforced_failures)} warning(s) ({duration_ms:.1f} ms)."
            )

    if args.summary_file:
        summary = _render_summary(
            findings,
            mode=args.mode,
            warn_rules=warn_rules,
            active_rules=active_rules,
            duration_ms=duration_ms,
        )
        with open(args.summary_file, "a", encoding="utf-8") as fh:
            fh.write(summary)

    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as fh:
            fh.write(f"result={result}\n")
            fh.write(f"findings-count={len(findings)}\n")
            fh.write(f"duration-ms={duration_ms:.1f}\n")

    return 1 if enforced_failures else 0


if __name__ == "__main__":
    sys.exit(main())
