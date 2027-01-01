# SDLC programmatic guards

`tools/ci/sdlc_guards.py` and `.github/workflows/sdlc-guards.yml` provide a fast (under 5 seconds,
typically under 100 ms), zero-dependency suite of programmatic diff guards for every repository in
the organisation.

Every guard runs strictly against **added lines (`+`)** or newly modified files in the PR/push git
diff, so untouched legacy code never blocks new work.

## Rules

| Rule ID | Scope | What it catches | Safe alternative |
|---|---|---|---|
| `openspec-oracle` | `openspec/changes/<id>/proposal.md` or `tasks.md` (excluding `archive/`) | Proposal or task edits with no machine-verifiable oracle | Add a non-empty `## Oracle` section or an explicit regression/invariant/visual test verification task |
| `display-string-key` | Added `*.swift` lines | SwiftUI `id: \.name`, `id: \.title`, `id: \.label`, `id: \.displayName` and Swift Charts `x: .value(..., <formatted string>)` | Use `Identifiable` / `id: \.id` for views; plot `Date` or numeric indices and format axis labels separately |
| `hostile-decode` | Added `*.swift`, `*.ts`, `*.tsx`, `*.js`, `*.jsx`, `*.mjs`, `*.cjs` lines | Swift `Dictionary(uniqueKeysWithValues:)`, unguarded `Int(<floating-point>)` conversions, and TS/JS string method calls or `as string` casts on `formData.get(...)` without a `typeof === "string"` guard | Use `Dictionary(_:uniquingKeysWith:)`, `Int(exactly:)` (or `.isFinite` + clamp), and `if (typeof val !== "string")` before calling string methods |
| `unicode-truncation` | Added TS/JS lines | UTF-16 `.slice(0, N)` or `.substring(0, N)` on user-facing display, caption, attribution or truncation strings | Use `Array.from(str).slice(0, N).join("")`, `[...str].slice(0, N).join("")`, or `Intl.Segmenter` |
| `pure-core-tests` | PRs modifying production files in pure-core directories (`RoastEngine/Sources/`, `LoopYearEngine/Sources/`, `KoinoriMorph/Sources/`, `src/lib/`, `app/lib/`) | Pure-core production edits with no paired test or invariant file in the PR diff | Add or update a test/invariant file under the same Swift package or production directory with at least one added test line, or document `invariant-exempt: <reason>` in the PR body |
| `provider-agnostic` | Added lines under `.github/workflows/`, `scripts/` or `openspec/` | Hardcoded AI vendor or model-family identifiers outside allow-listed docs or config schemas (Markdown filenames and direct shell or workflow CLI commands are allowed) | Inject provider/model settings via configuration, keep schemas in `*.schema.json` / `schemas/` / `ai-providers.*`, or escape intentionally |
| `surface-ripple` | Pull requests modifying user-facing app/web UI code (exempts docs-only, test-only, CI/infra-only, pure-core-only, `qa -> main` / `release/* -> main` promotion PRs, `push`, and `merge_group`) | User-facing UI PRs missing a `## Surface Ripple` checklist, duplicating or omitting any of the 8 downstream surfaces, leaving a surface blank/placeholder/bare `n/a`, or writing `tracked` without an issue reference | Add `## Surface Ripple` covering Onboarding, Paywall / Pricing, Settings / Defaults, Exports / Share / Print, Widgets / Notifications / Intents, Help / FAQ / Glossary / Empty states, App Store listing, and Marketing website (each listed once and marked `updated`, `n/a (<reason>)`, or `tracked (#<issue>)`), or write `Surface Ripple: none - <reason>` for internal refactors |

## Escape hatches

1. **Inline escape hatch** (all line-level rules and `openspec-oracle`): add
   `sdlc-guard-ignore: <reason>` on the same line or the line immediately above it. You may also
   scope it to one rule with `sdlc-guard-ignore[<rule-id>]: <reason>`. A reason of at least three
   characters is required; blank comments are rejected.
   - Swift / TS / JS: `// sdlc-guard-ignore: keys deduplicated by Set above`
   - YAML / Shell / Python: `# sdlc-guard-ignore: legacy migration note`
   - Markdown / OpenSpec: `<!-- sdlc-guard-ignore: copy-only documentation update -->`
2. **PR body exemptions**:
   - `pure-core-tests`: include `invariant-exempt: <reason>` (at least five characters, outside HTML
     comments) in the PR description.
   - `surface-ripple`: include `Surface Ripple: none - <reason>` (at least 10 characters and 2 real
     words, outside HTML comments and fenced code blocks, with no `## Surface Ripple` table present)
     for internal UI refactors with no user-facing behaviour change.
   Callers should include `edited` in `on.pull_request.types` so updating the PR body re-runs the
   check automatically.
3. **Allow-listed paths** (`provider-agnostic`): `README.md`, `CONTRIBUTING.md`, `CHANGELOG.md`,
   `*.schema.json`, `*.schema.yaml`, `*.schema.yml`, `schemas/**`, and `(ai-)?providers.(json|ya?ml|toml)`
   are allowed by default. Pass extra globs through the `provider-allowlist` workflow input.

## Consumer snippet

Add `.github/workflows/sdlc-guards.yml` to any repository:

```yaml
name: SDLC guards

on:
  pull_request:
    types: [opened, edited, synchronize, reopened]

permissions:
  contents: read

jobs:
  guards:
    uses: Frazzled-Productions/.github/.github/workflows/sdlc-guards.yml@v1
    with:
      mode: enforce
```

### Inputs

- `mode`: `enforce` (default) or `warn`.
- `warn-rules`: comma-separated rule IDs to downgrade to warnings while other rules stay enforced
  (for example `provider-agnostic,unicode-truncation`).
- `disable-rules`: comma-separated rule IDs to skip entirely.
- `pure-core-dirs`: newline- or comma-separated directories that override the default pure-core
  directory list.
- `provider-allowlist`: newline-separated globs exempt from `provider-agnostic`.
- `ui-paths`: newline-separated globs overriding the default user-facing UI path patterns for
  `surface-ripple`.
- `exclude`: newline-separated git pathspec globs excluded from diff scanning.
- `runs-on`: runner labels as a JSON array, JSON string, or raw label. Empty routes to
  `vars.LIGHT_RUNNER` when set, otherwise `ubuntu-latest`.
- `job-name`: custom job display name (default `SDLC programmatic guards`).
- `timeout-minutes`: job timeout in minutes (default `5`).

### Outputs

- `result`: `pass` or `fail`.
- `findings-count`: total number of findings across active rules.
- `duration-ms`: runtime of `tools/ci/sdlc_guards.py` in milliseconds.

## Recommended rollout

1. **Trial in warn mode (optional, 1-2 PRs):** wire the caller workflow with `mode: warn` (or
   `mode: enforce` plus `warn-rules:` for any rule you want to observe first) to confirm zero false
   positives against your repository layout.
2. **Enforce on PRs:** switch to `mode: enforce` with `pull_request.types: [opened, edited, synchronize, reopened]`.
3. **Require in branch ruleset:** add the check (`SDLC guards / SDLC programmatic guards`) to the
   base branch ruleset. The job handles PRs, pushes and merge groups.
   New branches compare against the empty tree. Unsupported events fail explicitly.
   Annotations show the first ten findings per severity. The summary retains the full list.

## Local CLI usage

Run the guards directly against any git commit range before pushing:

```sh
python3 tools/ci/sdlc_guards.py --base origin/main --head HEAD --mode enforce
```

For machine-readable output:

```sh
python3 tools/ci/sdlc_guards.py --base origin/main --head HEAD --json
```
