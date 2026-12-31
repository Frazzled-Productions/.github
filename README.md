# Frazzled-Productions/.github

The org's shared GitHub config + **reusable CI/automation workflows** - the workflow layer of the
[dev-toolkit-extraction-plan](https://github.com/Frazzled-Productions/ops/blob/main/dev-toolkit-extraction-plan.md)
(alongside the shared Claude skills and hooks in `ops/claude-home/` and `ops/standards/`; the old
`frazzled-claude` plugin is archived). `profile/README.md` is the public org page; everything else here is org-internal.

## Reusable workflows (`.github/workflows/`)

**Runner default (ops #345, from `v1.6.0`).** Every job that needs no Xcode (context budget, the five
OpenSpec workflows, test integrity, em-dash check, secret scan and the Lockfile gate) runs on the
caller's `runs-on` input when it passes one, otherwise on
`fromJSON(vars.LIGHT_RUNNER || '"ubuntu-latest"')`; their `runs-on` input defaults to `''`.
`LIGHT_RUNNER` is an organisation variable (`["light"]`, the two light runners on the Mac) visible to
private repositories only, and a reusable workflow reads `vars` as the caller's repository sees them:
a private caller that passes nothing lands on the light pool, a public one (website, poke-memory, this
repo) on GitHub-hosted `ubuntu-latest`. A repo-level `LIGHT_RUNNER` overrides it for one repo.
`em-dash-check` and `secret-scan` also still accept one raw label (`runs-on: self-hosted`). The Xcode
jobs (`ios-ci`, its Lockfile job, `ios-testflight`) keep `["self-hosted", "macOS", "ARM64"]`, the
app's own runner.

**Shared scripts (`tools/ios/`, `tools/ci/`).** The iOS workflows run `tools/ios/` (`ci-sim.sh` reap
and preboot, `retry-test-on-launch-failure.sh`, `with-build-lock.sh`, `lockfile_gate.py`,
`lockfile-check.sh`, generalised from koinori `origin/qa` 217b3f179), the secret scan
`tools/ci/gitleaks-install.sh` and the em-dash check, each fetched from this
repository at the workflow's own commit, as the OpenSpec workflows do (below). Their tests run in
`self-test.yml` on hosted Ubuntu against stubs, never a real simulator.

**`@main` pins.** plan-bee's `em-dash-check` and koinori-web's `em-dash-check` and `secret-scan`
callers pin `@main`, so they get a merge here at once, before any tag moves.
- **`ci.yml`** - parameterised CI (`workflow_call`): install + optional lint / typecheck / test / build,
  configurable node version, working directory and optional `runs-on` (defaults to the light route
  `vars.LIGHT_RUNNER`, else `ubuntu-latest`). Stack-agnostic (Next, Expo, plain Node). Used by
  `koinori-web`.

Consumer (thin caller in the app repo's `.github/workflows/`):
```yaml
jobs:
  ci:
    uses: Frazzled-Productions/.github/.github/workflows/ci.yml@v1
    with:
      node-version: '24'
      lint: npm run lint
      typecheck: npm run typecheck
      test: npm test
      build: npm run build
```
- **`em-dash-check.yml`** - the house-style job: fails when a PR or push adds a line containing an
  em dash. Diff-only, so old text never blocks new
  work. Inputs: `exclude` (git pathspec globs, one per line, em dashes only), `runs-on`. Callers add
  `edited` to their `pull_request` types so fixing the body re-runs it. Used by plan-bee, website,
  koinori-web and ops (checked 2026-10-23); the iOS apps call it too from ops #345 (`ios-ci.yml` no
  longer scans em dashes).
- **`ios-ci.yml`** - CI for the quick iOS apps (`workflow_call`), on the caller's self-hosted Mac
  runner: XcodeGen project check, repo- and Swift-version-scoped persistent build caches
  (`tools/ios/prepare-xcode-cache.sh`: `DerivedData`, `SourcePackages` via
  `-clonedSourcePackagesDirPath`, `engine-build` and `CompilationCache.noindex`, invalidated cleanly
  when `Package.resolved` changes and capped by `cache-cap-gb`), then one step under the host build
  lock (ops `scripts/build-lock.sh`; a warning and no lock when it is missing) with the engine
  package tests (optional `skip-engine-tests: true` when gated by `swift-pure-core-gate.yml`) and
  the app tests on the repo's own CI simulator (created if missing, erased and booted with one clean
  boot-timeout retry; named by `ci-simulator-name`, default the repo name in PascalCase plus
  `-CI-iPhone`), with `-test-timeouts-enabled YES` and one retry only on transient simulator
  boot/launch infrastructure failures (never hiding real test or build failures). A reap of the job's
  own workspace processes and CI simulator runs before and after. A light Lockfile gate decides
  whether the Lockfile job (every resolved package pinned, resolution leaves `Package.resolved`
  unchanged; with no `Package.resolved`, it fails if the build resolves any remote package) needs the
  Mac. Inputs: `project`, `scheme`, `engine-package`, optional `simulator` (device
  model, `iPhone 18 Pro`), `ci-simulator-name`, `test-time-allowance` (120 s), `lockfile` (on),
  `persistent-caches` (on), `cache-root`, `cache-cap-gb` (20), `skip-engine-tests` (off),
  `runs-on`, `timeout-minutes` (100, which covers up to 60 minutes waiting for the lock).
  Used by Loop Year and Roast Conductor.
- **`swift-pure-core-gate.yml`** - fast PR gate (`workflow_call`, `<60s` warm feedback) for
  pure-Swift core/engine packages, run on the organisation's light pool or GitHub-hosted Linux
  runners without touching Mac Xcode runners or the host build lock. Separates
  `swift build --build-tests` from `swift test --skip-build` so timing ceilings measure actual test
  runtime rather than cold compilation, and optionally times an invariant/property test subset on
  its own ceiling, excluding it from the main run (`tools/ios/swift_pure_core_gate.py`). Uses Swift-version- and
  `Package.resolved`-scoped persistent scratch caching under `<cache-root>/.pure-core/<repo>/` on self-hosted runners and `actions/cache` on
  GitHub-hosted runners. Inputs: `package-path` (required), optional `job-name`, `filter`,
  `invariant-filter`, `max-test-seconds` (60), `invariant-max-seconds` (30), `strict-timing` (on),
  `parallel` (on), `swift-test-args`, `persistent-cache` (on), `cache-root`, `cache-cap-gb` (10),
  `runs-on`, `timeout-minutes` (15). Outputs: `build-seconds`, `test-seconds`, `invariant-seconds`.
- **`visual-evidence.yml`** - lightweight UI PR gate and screenshot artefact helper (`workflow_call`)
  on the light route (`tools/ci/visual_evidence.py`). On UI PRs (matched against `ui-paths` globs or
  default iOS + web UI paths, plus optional opt-in label `visual-evidence`), either validates and
  uploads a local `evidence-dir` (rejecting symlinks and corrupt headers, checking optional
  light/dark and screen-size coverage, generating `manifest.json` and an inspectable `index.html`
  gallery) or verifies that the PR has a `visual-evidence*` artefact on its head SHA or a
  `## Visual evidence` section in the PR body (screenshots or `no-visual-change: <reason>`),
  posting one sticky PR comment (`<!-- visual-evidence -->`) for Reviewer and Fraser. Inputs:
  optional `ui-paths`, `opt-in-label`, `evidence-dir`, `artifact-prefix`, `retention-days` (14),
  `min-screenshots` (1), `require-appearances`, `require-sizes`, `warn-only` (false), `force`
  (false), `post-comment` (true), `runs-on`. Caller needs `contents: read`, `actions: read`,
  and `edited` in `pull_request.types`. Grant `pull-requests: write` only for comments.
  When strict checks depend on a fresh upload, put both jobs in the same caller workflow
  and set `needs: [screenshots]` on the gate, using the upload job ID in place of `screenshots`.
- **`ios-testflight.yml`** - archive and upload to TestFlight (`workflow_call`): the Release
  RevenueCat key copied in and removed afterwards, then the engine tests and the app's own
  `tools/release/testflight.sh` in one step under the host build lock, with a reap before and after.
  Job timeout default 130 minutes (lock wait plus archive).
  Inputs: `engine-package`, `secrets-xcconfig`, `asc-key-id`, `asc-issuer-id`, optional
  `release-script`, `runs-on`, `timeout-minutes`. Consumer snippets are in each file's header.
  The caller must run it only after CI passes on the same main commit (`workflow_run` on CI plus a
  gate job); see the header of `ios-testflight.yml`.
- **`test-integrity.yml`** - flags deleted test files, new skips (XCTSkip, withKnownIssue,
  `.disabled(`, `.skip(`, `.only(`, `test.fixme`), changed snapshot or visual baselines and changed
  thresholds, in one sticky PR comment, and fails unless the PR body has a `## Test changes` section
  naming each flagged file. Inputs: `warn-only` (pass with warnings, for a trial period), `runs-on`,
  `extra-test-pattern`, `extra-snapshot-pattern`, `pr-number` (check a bot PR from a
  `workflow_dispatch` run on its branch). OpenSpec files (`openspec/**`) never count as tests. The caller needs `pull-requests: write` and the
  `edited` PR event type, so fixing the PR body re-runs it. Snippet in the file header.
- **`secret-scan.yml`** - gitleaks over the history reachable from the caller's HEAD (`workflow_call`;
  a stale fetched ref on a self-hosted workspace is not scanned), pinned by version and a checksum per
  platform. Runs on Linux X64 and macOS ARM64 (the light runners), installed into the job's temp folder
  with no sudo. Lifted from koinori's own `secret-scan.yml`. Free alternative to GitHub secret scanning
  on private repos. Inputs: optional `gitleaks-version`, `gitleaks-sha256` (linux_x64),
  `gitleaks-sha256-darwin-arm64`, `runs-on`.
- **`swiftlint.yml`** - pinned, checksum-verified SwiftLint (`tools/ci/swiftlint-install.sh`, `0.65.1`)
  on the light route (Linux X64/ARM64 via `swiftlint-static` or macOS via `portable_swiftlint`).
  Layers a curated strict default config (`tools/ci/swiftlint-default.yml`: blocks `force_unwrapping`,
  `force_cast`, `force_try`, giant functions/types/files/closures, high cyclomatic complexity,
  `fatal_error_message`, standalone swallowed `try?` and empty `catch` blocks) beneath any repo-local
  `.swiftlint.yml` (including custom regex rules). Supports baseline ratcheting (`baseline`), strict
  mode (`strict`, default `true`) and gradual adoption (`warn-only`). Inputs: optional
  `working-directory`, `paths`, `config`, `use-default-config`, `baseline`, `strict`, `warn-only`,
  `swiftlint-version`, platform checksums, `job-name`, `runs-on`, `timeout-minutes`.
- **`swiftformat.yml`** - pinned, checksum-verified SwiftFormat `--lint`
  (`tools/ci/swiftformat-install.sh`, `0.64.8`) on the light route (Linux X64/ARM64 and macOS),
  honouring repo-local `.swiftformat` files via `--base-config` so nested overrides still apply.
  Inputs: optional `working-directory`, `paths`, `config`, `swift-version`, `exclude`, `warn-only`,
  `swiftformat-version`, platform checksums, `job-name`, `runs-on`, `timeout-minutes`.
- **`periphery.yml`** - pinned, checksum-verified Periphery Swift dead-code scan
  (`tools/ci/periphery-install.sh`, `3.8.0`). Defaults to `["self-hosted", "macOS", "ARM64"]` (configurable
  `runs-on`, e.g. `macos-latest`) and acquires `tools/ios/with-build-lock.sh` around builds so it
  never collides with `ios-ci.yml`. Supports baseline ratcheting (`baseline`, failing loudly on new
  dead code under `--strict` while recorded debt never blocks), Xcode projects/schemes and SwiftPM
  packages. Inputs: optional `working-directory`, `config`, `project`, `schemes`, `baseline`,
  `fail-on-missing-baseline`, `strict`, `warn-only`, `retain-public`, `retain-swift-ui-previews`,
  `retain-codable-properties`, `exclude-tests`, `index-exclude`, `report-exclude`, `skip-build`,
  `index-store-path`, `build-arguments`, `use-build-lock`, `periphery-version`,
  `periphery-sha256-darwin`, `job-name`, `runs-on`, `timeout-minutes`.
- **`knip.yml`** - fast (~2 s after install) Knip dead-file, unused-export and unused-dependency scan
  for TypeScript, JavaScript and Next.js repositories, defaulting to the light route
  (`vars.LIGHT_RUNNER`, else `ubuntu-latest`). Auto-detects
  npm, pnpm or yarn lockfiles, prefers repository-local `node_modules/.bin/knip` when present or runs
  pinned `knip@6.59.0`, and supports `working-directory`, `warn-only` (`--no-exit-code`), `strict`,
  `production`, `max-issues`, `include`/`exclude` and monorepo `workspace` filters.

### Swift compiler warnings

Use a clean build so incremental compilation cannot hide diagnostics. This job needs
`contents: read`. The default runs `swift build` on the light route (`vars.LIGHT_RUNNER`,
else `ubuntu-latest`). For Xcode, use a trusted,
literal Bash command or a checked-in script. Never pass PR text as a command.

```yaml
jobs:
  warnings:
    permissions:
      contents: read
    uses: Frazzled-Productions/.github/.github/workflows/swift-warning-ratchet.yml@v1
    with:
      runs-on: macos-latest
      command: xcodebuild -scheme App -destination 'generic/platform=iOS Simulator' clean build
      baseline: .swift-warnings
```

To reuse a build, replace `command` with `log-file: build.log` and optionally set
`log-artifact: compiler-output` with `needs: build` for an earlier job's uploaded log.
Capture raw stdout and stderr before formatting. Strip the producing checkout prefix
from paths if the two jobs have different workspace locations. Empty files, missing
configured files and failed commands fail the job.

Omit `baseline` to require zero warnings. From the consumer root, generate the initial
list using a local checkout of this repository and a successful clean build log.

```bash
python3 ../.github/tools/ci/swift_warnings.py --snapshot build.log > .swift-warnings
```

Blank lines and lines starting with `#` in the baseline are ignored.
The comparison strips colour and the current checkout prefix, then counts exact warning
lines including file, line, column and message. Moving a warning or adding a duplicate
fails even if another disappears. Removed warnings pass. Rerun the snapshot command
and commit the reviewed deletions with each fix to prevent regressions. CI never writes
to the branch. Use the same toolchain and build settings when refreshing the list.

### Live deployment smoke checks

Add this job after deployment for pokememory.com, koinori.com or frazzledproductions.com.
Use the canonical HTTPS origin. The defaults check `/`, `/privacy` and `/terms` in
parallel with GET requests, an eight-second socket timeout and no redirect following.
Network errors and 5xx responses get two retries after one and two seconds.
Other status failures and missing headers fail immediately.

```yaml
jobs:
  smoke:
    needs: deploy
    permissions: {}
    uses: Frazzled-Productions/.github/.github/workflows/web-deploy-smoke.yml@v1
    with:
      base-url: https://pokememory.com
```

Every route must return exactly 200 and non-empty Content-Security-Policy,
Strict-Transport-Security, X-Frame-Options, X-Content-Type-Options, Referrer-Policy
and Permissions-Policy headers. The check verifies presence only. Override either
list with one entry per line, and pass `runs-on` to override the light runner default
(`vars.LIGHT_RUNNER`, else `ubuntu-latest`). For example, a tutor-proxy Worker exposing a public
health endpoint could use the following inputs with its own deployed origin and policy.

```yaml
with:
  base-url: ${{ vars.TUTOR_PROXY_ORIGIN }}
  paths: /health
  required-headers: |
    Strict-Transport-Security
    X-Content-Type-Options
```

### Code duplication

After release, add this job to a caller triggered by `pull_request` with `contents: read`.

```yaml
jobs:
  duplication:
    uses: Frazzled-Productions/.github/.github/workflows/code-duplication.yml@v1
    with:
      paths: |
        Sources
        web/src
      ignore: '**/vendor/**,**/fixtures/**'
```

Omit `paths` to scan the repository. jscpd 4.0.5 scans Swift, TS/TSX, JS/JSX and Python
(default `min-lines: 5`, `min-tokens: 50`, up to 100,000 lines and 5 MB per file).
It skips common test, generated, preview, snapshot, dependency, build, OpenSpec and docs paths.
Use comma-separated additional globs with `ignore`. The usual `runs-on` override applies.
Runners need Node, npm and Python 3.

The job compares against the PR or merge group base, or the previous push SHA.
Each reported file pair and copied fragment counts once per occurrence. Moving a block down
a file preserves its fingerprint. Renaming a file or changing a duplicated block can flag it
again. A new fingerprint fails even if the total falls. Set `baseline-count` for an additional
ceiling. With no comparison revision, the starting allowance is empty.

For a fixed allowance, run with `warn-only: true` and commit the summary's JSON array
as e.g. `.github/clones.json`. Then set `baseline-file: .github/clones.json` and remove
`warn-only`. The job reads that file from the comparison revision when available, otherwise
from the checkout. Refresh the array after removing debt to prevent its reintroduction.
A missing or empty baseline fails in strict mode. In warning mode it emits a warning and
scans with an empty allowance so the summary can seed a replacement file. Scanner errors
still fail in warning mode.

### OpenSpec tooling
Moved here from roast-conductor (owner decision 23 October 2026, `ops/research/openspec-trial-2026-10-21.md`,
"Review after Roast Conductor 1.0") so each app repo adopts OpenSpec with short callers. Every one of
these fetches its Python and shell tools from **this repository at the commit the workflow runs from**
(`job.workflow_sha`, the tag or SHA the caller pins; an annotated tag is resolved to its commit) into
the runner's temp folder, never from the
caller's tree, so a PR cannot change the guard it is judged by. The tools and their tests live in
`tools/openspec/` and `tools/ci/`; `self-test.yml` runs the tests on every PR here. Runner default: the
light route above (the light runners have git, gh, jq and python3). Every job installs one pinned,
checksum-verified OpenSpec binary with `tools/ci/openspec-install.sh`, the only place that names the
version, on Linux X64 and macOS ARM64. `install-openspec` is still accepted and does nothing. Snippets are
in each file's header.
- **`openspec-archive.yml`** - the archive bot. On the caller's push to the base branch (or "Run
  workflow") it validates and archives each active change independently with `openspec archive <name> --yes`, checks the result
  (`tools/openspec/archive.py`), pushes the archive branch, opens the PR, approves that PR's own held
  checks (`tools/openspec/approve_runs.py`: only the bot's own PR, from the archive branch into the base
  branch in the same repository, at the commit just pushed, with only plain files under `openspec/`
  changed, and only held `pull_request` runs the bot triggered) and turns on auto-merge. Incomplete
  changes (one or more unticked tasks by `openspec list --json`) are skipped with a `::warning::`
  annotation and left in place so they never block completed changes from archiving; if a completed
  change fails archiving or strict checks, its working-tree edits are rolled back so other completed
  changes still archive cleanly before the failed change is reported. It first stops
  if the base branch's ruleset requires a check not in `required-contexts`. On the caller's `schedule`
  it instead runs the stuck job: an issue when an archive PR has been open longer than `stuck-minutes`.
  Failures open an issue labelled `openspec`, which opens with the real error lines; a later failure of the same change edits that issue in place (the newest error, the run link and how many runs have failed) and adds no comment, so it notifies once (.github #45); the
  failing step's log ends with the same lines as error annotations. When a later run archives the
  change, the bot comments on its own failure issue for it (linking the run and the archive PR) and
  closes it, once auto-merge is on (if a check then fails, the stuck job opens its own issue). Inputs: `required-contexts` (required, one
  per line), optional `runs-on`, `archive-branch` (default `openspec-archive`), `base-branch` (`main`),
  `stuck-minutes` (30), `skip-not-started` (no longer used, kept so existing callers still work; every
  incomplete change with unticked tasks is now skipped with a warning annotation, while `archive.py
  simulate` in the overlap check does not skip them), `install-openspec`. Past 200 characters of change names, the PR title and any failure issue's title
  give the count and the bodies keep the list. The caller job grants `actions: write`, `contents: write`,
  `pull-requests: write`, `issues: write`, `checks: read`; the repo needs "Allow GitHub Actions to
  create and approve pull requests".
- **`openspec-overlap.yml`** - on a PR: `openspec validate --strict` on each change it adds or edits,
  then fails if another open PR's delta MODIFIES, REMOVES or RENAMES the same requirement, or a target is
  no longer on the base branch (`tools/openspec/overlap.py`). Inputs: optional `runs-on`, `base-branch`,
  `install-openspec`.
  The caller job grants `contents: read`, `pull-requests: read`.
- **`openspec-changed-files.yml`** - output `docs-only`: `'true'` when every changed file is a plain file
  under `openspec/`, or Markdown at the root, in `docs/` or in `.claude/`, with deletions only under
  `openspec/` (`tools/ci/changed_files.py`; judged from git, renames split). Inputs: optional `runs-on`,
  `base-branch` (what a `workflow_dispatch` run is compared with).
- **`openspec-docs-check.yml`** - the quick real check a docs-only change gets instead of the full
  build: the archive checks (including `openspec validate --archived`: every archived change has all
  its tasks ticked), strict validation of active changes, the requirement length lint
  (`tools/openspec/requirement_length.py`: an ADDED or MODIFIED requirement in an active change's delta
  over OpenSpec's 500 characters fails, since `openspec validate --changes --strict` lets a MODIFIED one
  through and the archive after merge then fails, ops #313) and Markdown sanity. Before moving `v1` to a
  release that adds a check, run it on each caller (`openspec validate --archived` there) so no
  caller's `main` turns red. Inputs:
  `job-name` (so it can report under the caller's required check name), optional `runs-on`,
  `install-openspec`.
- **`openspec-required.yml`** - "OpenSpec required / OpenSpec required": a PR that changes more than
  docs must carry an OpenSpec change (`tools/openspec/required.py`). Docs-only PRs pass (the
  `changed_files.py` docs rule, plus the context budget file), and so do the archive bot's PRs, with no
  exemption by author or branch. Dependabot PRs pass when they only change dependency manifests, lock
  files, Xcode project files (`*.xcodeproj/project.pbxproj`, a root `project.yml`) or workflow files. Otherwise the PR must add or edit an active change in
  `openspec/changes/<name>/` whose head has a delta or `skip_specs: true`; with no `openspec/` at all it
  fails with "adopt OpenSpec first" and the kit's path (`ops/standards/openspec-adoption/README.md`).
  The one exception: the `no-spec` label added by `fraserbrookhouse` (from the PR's issue events; fixed
  in the tool, not an input) plus a `## No spec` section in the PR body, logged in the run and in one PR
  comment. No `if:` on the job, git, python3 and `gh` only. Inputs: optional `runs-on`, `budget-file`,
  `warn-only` (honoured only in this repo, for its self-test). The caller runs on `opened, synchronize, reopened, labeled,
  unlabeled` and grants `contents: read`, `pull-requests: write`, `issues: read`.
- **`context-budget.yml`** - "Context budget / Context budget": a ceiling on the instruction surface, a
  port of Koinori's `check-context-budget.sh` (`tools/ci/context_budget.py`). The budget file (input
  `budget-file`, default `.github/context-budget.txt`) holds `<path or GLOB:pattern or
  RULES_UNSCOPED><TAB><max lines>`; over budget fails, under only prints a note, a missing file fails
  with a seed of today's counts. On a PR, a raised entry needs an added `# <old> -> <new> on <date>:
  <reason>` line directly above it, and a removed one a `# removed <spec>: <reason>` line. No `if:` on
  the job; git and python3 only. Inputs: optional `runs-on`, `budget-file`.

`install-openspec` (default `false`) no longer does anything: the archive, overlap and docs-only check
workflows install the pinned binary on every runner, so `runs-on: '"ubuntu-latest"'` needs nothing else.
The input stays so existing callers keep working (ops #363).
The adoption kit, with every caller in a Mac and a GitHub-hosted variant and the rollout order (ship,
add the callers and the archive caller's `required-contexts`, see both report on a PR, then require
them), is `ops/standards/openspec-adoption/`.

A caller on `pull_request` runs the workflow file from the PR's own merge commit, so a PR could still
repoint its caller at another ref; the required checks and review catch that, as for any workflow
edit. The push and schedule callers (the archive bot) always run from the base branch.

Callers need no `secrets: inherit`: none of these workflows declares a secret.

## Command centre liveness (not reusable)
`command-centre-liveness.yml` runs here, not in callers, on GitHub-hosted Ubuntu (free, public repo). It
reads the repository variables the ops machines write: `CC_HEARTBEAT_AT` (the laptop's stall watcher,
every run), `CC_NOW_MD_AT` (the `now.md` job), `CC_MAC_AWAKE` (the laptop's trigger, "awake since" and
"last tick"), `CC_TRIGGER_AT` (that trigger's last tick, relayed by the watcher) and `CC_HOST_AWAKE` (the
always-on host's clock, same shape). It opens one issue (mentioning nobody: the ops daily card's Health
line names it) when the watcher is over 30 minutes old while the Mac has been awake for 30 minutes, when
the trigger is silent while the watcher runs only on the backstop cron, when the host has not ticked for
30 minutes (at any hour), or when `now.md` is over 26 hours old; it edits the issue while the outage
lasts and closes it when no rule holds. A laptop that is off opens nothing (ops OpenSpec
`always-on-host`, Fraser's ruling of 13 November 2026): the page says when it was last seen. A variable
never written is "not connected". Its cron asks for every 3 hours, but GitHub delivers it about every 3
to 5 hours, so it is a coarse alarm. Logic and tests: `tools/liveness/`. Runbook:
`ops/runbooks/command-centre.md`.

## Reusable composite actions (`actions/`)
Callers with custom jobs (such as Koinori's multi-job Mac CI or Playwright visual suites) can drop
in composite actions at `@v1` without migrating their whole workflow:
- **`Frazzled-Productions/.github/actions/mac-xcode-cache@v1`** (`tools/ios/prepare-xcode-cache.sh`) -
  prepares repo- and Swift-version-scoped `DerivedData`, SwiftPM `SourcePackages`
  (`-clonedSourcePackagesDirPath`), `engine-build` and `CompilationCache.noindex` outside the
  workspace, clears `SourcePackages`, `DerivedData` and `engine-build` when `Package.resolved`
  changes, and prunes obsolete Swift toolchains before enforcing `cap-gb`. Outputs: `cache-dir`,
  `derived-data-path`, `source-packages-path`, `engine-build-path`, `compilation-cache-path`,
  `swift-version`, `lockfile-hash`, `invalidated`, `xcodebuild-cache-args`, `swift-cache-args`.
- **`Frazzled-Productions/.github/actions/mac-xcode-sim-test@v1`** (`tools/ios/run-sim-tests.sh`) -
  runs `xcodebuild test` against the repo's dedicated CI simulator with pre/post process reap,
  optional host build lock (`with-build-lock.sh`), cache paths from `mac-xcode-cache`, one clean
  boot-timeout retry in `ci-sim.sh preboot` and one clean retry for transient simulator
  boot/launch infrastructure timeouts (never retrying real test assertions, crashes or build
  errors).
- **`Frazzled-Productions/.github/actions/visual-evidence@v1`** (`tools/ci/visual_evidence.py`) -
  validates a folder of Simulator or browser screenshots (PNG, JPEG or WebP header check, symlink
  rejection, optional `require-appearances: light,dark` and `require-sizes: mobile,desktop`
  coverage), builds `manifest.json` and a self-contained `index.html` gallery, uploads the artefact
  and optionally posts one sticky PR comment with direct links for Reviewer and Fraser.

## Migration guide: fast/slow CI split (100x SDLC)
Every new input and workflow is additive, so existing callers pinned to `@v1` keep working with zero
changes when the tag moves. The first ios-ci build will be cold as caches move from
`<repo>/` to `<repo>/<swift-slug>/`. Old flat cache directories remain until the cap triggers pruning. Adopt the fast/slow split per repo in three steps:

### 1. Required-check split and GitHub Merge Queue pattern
Separate **fast PR gates** (every push, including drafts; `<60s` on light / hosted Linux runners)
from **slow Mac Xcode and full integration gates** (ready PRs, `merge_group` and `push` to `main`):

| Layer | Trigger | Runners | Recommended checks |
|---|---|---|---|
| Fast PR gates | `pull_request` (`opened`, `edited`, `synchronize`, `reopened`, `labeled`) | Light pool (`LIGHT_RUNNER`) / `ubuntu-latest` | `em-dash-check.yml`, `secret-scan.yml`, `context-budget.yml`, `test-integrity.yml`, `openspec-required.yml`, `openspec-overlap.yml`, `swift-pure-core-gate.yml`, `visual-evidence.yml` |
| Slow / ready-PR & Merge Queue gates | `pull_request` (`ready_for_review` + non-draft), `merge_group`, `push` (`main`) | Self-hosted Mac Xcode runner (`["self-hosted", "macOS", "ARM64"]`) or hosted Playwright/e2e | `ios-ci.yml` (or custom Mac job with `actions/mac-xcode-cache` + `actions/mac-xcode-sim-test`), full e2e / visual screenshot capture (`actions/visual-evidence`) |

When enabling **GitHub Merge Queue** on a repo:
1. Add `merge_group:` to the `on:` block of both the fast and slow workflows so GitHub receives all
   required check contexts on queued merge commits (`merge_group` always runs the full Mac Xcode
   build, never skipping for draft status).
2. Keep fast gates required on every PR push (drafts get instant `<60s` pure-core and hygiene
   feedback without touching the Mac build lock).
3. Keep the slow Mac Xcode check (`Engine and app tests / Engine and app tests`) required for merge
   so a PR only enters the merge queue once ready and green, and `merge_group` validates the final
   combined tree before landing on `main`.

### 2. Per-repo rollout snippets

**`roast-conductor` and `loop-year` (`ios-ci.yml` callers)**
1. Add a fast `pure-core` job in `.github/workflows/ci.yml` that runs on every push (including
   drafts), with no dependency on the ready-PR debounce gate:
   ```yaml
   pure-core:
     name: Pure-core Swift tests
     uses: Frazzled-Productions/.github/.github/workflows/swift-pure-core-gate.yml@v1
     with:
       package-path: RoastEngine # or LoopYearEngine
       max-test-seconds: 60
   ```
2. Existing `ios-ci.yml` calls automatically gain Swift-version cache scoping, `Package.resolved`
   invalidation and simulator boot-timeout retry once `@v1` moves. Once `Pure-core Swift tests` is
   a required check, optionally pass `skip-engine-tests: true` to `ios-ci.yml` so the Mac runner
   spends its locked slot on XcodeGen and simulator app tests only.
3. Add `.github/workflows/visual-evidence.yml` calling `visual-evidence.yml@v1` with
   `warn-only: true` first, then switch to `warn-only: false` once UI PRs routinely upload
   Simulator screenshots via `actions/visual-evidence@v1` or attach proof under `## Visual evidence`.

**`koinori` (custom Mac Xcode CI)**
1. Replace inline DerivedData / SourcePackages setup in `.github/workflows/ci.yml` with
   `Frazzled-Productions/.github/actions/mac-xcode-cache@v1` (`project: Koinori/Koinori.xcodeproj`),
   passing its `derived-data-path`, `source-packages-path` and `compilation-cache-path` outputs to
   `Frazzled-Productions/.github/actions/mac-xcode-sim-test@v1`.
2. In the UI smoke / UI test job, upload captured Simulator screenshots using
   `Frazzled-Productions/.github/actions/visual-evidence@v1` (`artifact-name: visual-evidence-ios`,
   `require-appearances: light,dark`, `post-comment: true`).
3. Pair with `visual-evidence.yml@v1` (`warn-only: true` initially) on PRs, and wire any extracted
   pure-Swift core package to `swift-pure-core-gate.yml@v1` (note: `KoinoriMorph` links a macOS
   xcframework binary target, so run it on `runs-on: '["light"]'` rather than Linux).

**`koinori-web`, `poke-memory` and `website` (web repos)**
1. Inside Playwright or browser visual jobs (for example `poke-memory`'s `visual-regression.yml`,
   or new screenshot smoke steps in `koinori-web` and `website`), drop in
   `Frazzled-Productions/.github/actions/visual-evidence@v1` with
   `require-appearances: light,dark` and `require-sizes: mobile,desktop` so every UI PR gets an
   inspectable gallery artefact and sticky PR comment.
2. Add a thin `.github/workflows/visual-evidence.yml` calling `visual-evidence.yml@v1`
   (`warn-only: true` during trial, then `false`) with repo-specific `ui-paths` if needed.
3. `koinori-web` already calls `ci.yml@v1`; `website` can optionally migrate its lint/typecheck/
   test/build jobs to `ci.yml@v1` after verifying `.nvmrc` parity.

## Self-test and releasing
`self-test.yml` runs actionlint and zizmor (over both `.github/workflows/` and `actions/`) on every
PR and on main (GitHub-hosted Ubuntu, never the Mac runner: this repo is public), plus
`test-integrity` and `visual-evidence` on this repo's own PRs in warn-only mode, the unit tests of
`tools/` (OpenSpec tools with the pinned `openspec` binary, `swift_pure_core_gate.py`,
`visual_evidence.py`, liveness, and workflow structure/shape guards), and the
`openspec-changed-files`, `openspec-overlap` and `openspec-required`
(warn-only, its "adopt OpenSpec first" result checked) workflows against this repo, proving the tools
fetch. `Context budget` checks this repo's own `.github/context-budget.txt`. It also runs the
`tools/ios` and `tools/ci` script tests (`prepare-xcode-cache`, `run-sim-tests`, `ci-sim`, `retry`,
`with-build-lock`, `gitleaks-install`, `openspec-install`) with shellcheck, and calls
`em-dash-check` with no `runs-on`, a raw label and a JSON string, proving each routing form starts.

`main` is protected by a repo ruleset: changes land by PR only, and `actionlint and zizmor` plus
`Test integrity / Test integrity` must pass (admins can bypass only through a PR).

### RELEASING
Callers pin the moving major tag `@v1`, so a merge to main changes nothing in consumers until the
tag moves. `v1.0.0` (2026-10-17) is the first release.
1. Change on a branch; prove it on one caller by pointing that caller at the branch ref in a draft PR.
2. Merge here once self-test and the caller's run are green.
3. Tag the new main head `vX.Y.Z` (annotated), then move `v1` to its commit:
   `git tag -a v1.0.1 -m "..." && git tag -f v1 v1.0.1^{} && git push origin v1.0.1 && git push -f origin v1`.
   `v1` may be lightweight (as above) or annotated: for an annotated tag GitHub gives
   `job.workflow_sha` as the tag object, and the OpenSpec workflows' tools fetch resolves it to its
   commit (from v1.2.0; v1.1.0's fetch refuses it). Always point `v1` at the commit (`^{}`), never at
   another tag.
4. A breaking change (renamed or removed input, new required secret) gets a new major tag (`v2`) and
   a PR in each caller; `v1` stays where it is.

**`v1.6.0` (ops #345, light-runner-shared-ci).** Light jobs default to the light route; `ios-ci` and
`ios-testflight` gain the reap, the per-repo CI simulator, layered timeouts, one launch retry and the
host build lock; `ios-ci` gains the gated Lockfile job and loses its em-dash step; `secret-scan` runs on
Mac and Linux and scans HEAD only; `em-dash-check` gains the AI-attribution check. Every input change
is additive or a default, so it is a minor release. `v1` moves to it at the all-at-once landing with
the five companion changes, after the house-style job has run on each caller's latest PR.

```yaml
jobs:
  test:
    name: Engine and app tests
    uses: Frazzled-Productions/.github/.github/workflows/ios-ci.yml@v1
    with:
      project: LoopYear.xcodeproj
      scheme: LoopYear
      engine-package: LoopYearEngine
```

This repo is **public**, so private org repos can call its workflows without any Access setting
(GitHub applies the **Settings → Actions → Access** policy only to private and internal repos). If it
is ever made private, that setting must allow org repositories, or every consumer breaks.

## Not planned
Planned for porting from Poke Memory in June 2026, then dropped because no live repo needs them:
- `auto-review`, `auto-release`, `auto-issue` / `auto-pr`. The App spec they needed,
  [`frazzled-bot.md`](frazzled-bot.md), is parked with them.

## Shared templates
- **`PULL_REQUEST_TEMPLATE.md`** - the org default PR template (Evidence, Not done, `Refs #`). A repo's
  own template overrides it.
- **[`templates/dependabot.yml`](templates/dependabot.yml)** - the reference Dependabot config
  (7-day cooldown, grouped minor and patch, github-actions, `target-branch: qa` behind a qa gate).
  There is no inheritance, so each repo keeps a copy.

The org is on GitHub Team (`gh api orgs/Frazzled-Productions -q .plan.name`), but secrets and
ruleset bypasses are still wired per repo.

## App Store preflight

Use [asc-preflight.yml](.github/workflows/asc-preflight.yml) for iOS pull requests
and release tags. See [App Review lessons](docs/app-review-lessons.md) for local
commands, metadata conventions and the rejection ledger. Pin a reviewed revision
containing this workflow. Omit the inputs and secrets for source checks alone.

```yaml
name: App Store preflight
on:
  pull_request:
  push:
    tags: ['v*']
permissions:
  contents: read
jobs:
  preflight:
    uses: Frazzled-Productions/.github/.github/workflows/asc-preflight.yml@main
    with:
      app-id: ${{ github.event_name == 'push' && vars.ASC_APP_ID || '' }}
    secrets:
      ASC_KEY_ID: ${{ github.event_name == 'push' && vars.ASC_KEY_ID || '' }}
      ASC_ISSUER_ID: ${{ github.event_name == 'push' && vars.ASC_ISSUER_ID || '' }}
      ASC_PRIVATE_KEY: ${{ github.event_name == 'push' && secrets.ASC_PRIVATE_KEY || '' }}
```

Set ASC_APP_ID to the numeric Apple ID to enable live checks on trusted tags.
Optionally pass `version-id` to select the submission and `runs-on` to override
the light runner default.
