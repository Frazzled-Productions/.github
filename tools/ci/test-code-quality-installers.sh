#!/usr/bin/env bash
# test-code-quality-installers.sh: offline tests for swiftlint-install.sh, swiftformat-install.sh
# and periphery-install.sh. Serves fixture zips from a file:// URL so no network is used.
#
#   tools/ci/test-code-quality-installers.sh

set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SWIFTLINT_SCRIPT="$HERE/swiftlint-install.sh"
SWIFTFORMAT_SCRIPT="$HERE/swiftformat-install.sh"
PERIPHERY_SCRIPT="$HERE/periphery-install.sh"

PASS=0; FAIL=0
ok()  { PASS=$((PASS+1)); printf '  ok: %s\n' "$1"; }
bad() { FAIL=$((FAIL+1)); printf '  FAIL: %s\n' "$1"; }

T="$(mktemp -d "${TMPDIR:-/tmp}/codequalityinstall.XXXXXX")"
trap 'rm -rf "$T"' EXIT
sum() { shasum -a 256 "$1" | awk '{ print $1 }'; }

make_zip() {
  local zip_path="$1"; shift
  local stage
  stage="$(mktemp -d "$T/stage.XXXXXX")"
  while [ "$#" -gt 0 ]; do
    local name="$1" content="$2"
    shift 2
    printf '%s\n' "$content" > "$stage/$name"
    chmod +x "$stage/$name"
  done
  (cd "$stage" && zip -q "$zip_path" ./*)
}

# --- SwiftLint fixtures ---
SL_V=0.99.0
mkdir -p "$T/sl/$SL_V"
make_zip "$T/sl/$SL_V/swiftlint_linux_amd64.zip" "swiftlint-static" '#!/bin/sh
echo "fake swiftlint linux_x64"'
make_zip "$T/sl/$SL_V/swiftlint_linux_arm64.zip" "swiftlint-static" '#!/bin/sh
echo "fake swiftlint linux_arm64"'
make_zip "$T/sl/$SL_V/portable_swiftlint.zip" "swiftlint" '#!/bin/sh
echo "fake swiftlint darwin"'
SL_LX64=$(sum "$T/sl/$SL_V/swiftlint_linux_amd64.zip")
SL_LARM=$(sum "$T/sl/$SL_V/swiftlint_linux_arm64.zip")
SL_MAC=$(sum "$T/sl/$SL_V/portable_swiftlint.zip")

echo "swiftlint-install.sh"
D="$(mktemp -d "$T/dest.XXXXXX")"
OUT=$(RUNNER_OS=Linux RUNNER_ARCH=X64 SWIFTLINT_BASE_URL="file://$T/sl" \
  bash "$SWIFTLINT_SCRIPT" "$SL_V" "$SL_LX64" "$SL_LARM" "$SL_MAC" "$D" 2>&1)
RC=$?
if [ "$RC" -eq 0 ] && [ "$("$D/swiftlint" version)" = "fake swiftlint linux_x64" ]; then
  ok "Linux X64 installs swiftlint-static as swiftlint"
else bad "SwiftLint Linux X64: rc $RC: $OUT"; fi

D="$(mktemp -d "$T/dest.XXXXXX")"
OUT=$(RUNNER_OS=Linux RUNNER_ARCH=ARM64 SWIFTLINT_BASE_URL="file://$T/sl" \
  bash "$SWIFTLINT_SCRIPT" "$SL_V" "$SL_LX64" "$SL_LARM" "$SL_MAC" "$D" 2>&1)
RC=$?
if [ "$RC" -eq 0 ] && [ "$("$D/swiftlint" version)" = "fake swiftlint linux_arm64" ]; then
  ok "Linux ARM64 installs swiftlint-static as swiftlint"
else bad "SwiftLint Linux ARM64: rc $RC: $OUT"; fi

D="$(mktemp -d "$T/dest.XXXXXX")"
OUT=$(RUNNER_OS=macOS RUNNER_ARCH=ARM64 SWIFTLINT_BASE_URL="file://$T/sl" \
  bash "$SWIFTLINT_SCRIPT" "$SL_V" "$SL_LX64" "$SL_LARM" "$SL_MAC" "$D" 2>&1)
RC=$?
if [ "$RC" -eq 0 ] && [ "$("$D/swiftlint" version)" = "fake swiftlint darwin" ]; then
  ok "macOS ARM64 installs portable_swiftlint"
else bad "SwiftLint macOS ARM64: rc $RC: $OUT"; fi

D="$(mktemp -d "$T/dest.XXXXXX")"
OUT=$(RUNNER_OS=macOS RUNNER_ARCH=ARM64 SWIFTLINT_BASE_URL="file://$T/sl" \
  bash "$SWIFTLINT_SCRIPT" "$SL_V" "$SL_LX64" "$SL_LARM" "$SL_LX64" "$D" 2>&1)
RC=$?
if [ "$RC" -ne 0 ] && [ ! -e "$D/swiftlint" ]; then
  ok "SwiftLint rejects wrong checksum"
else bad "SwiftLint wrong checksum: rc $RC: $OUT"; fi

# --- SwiftFormat fixtures ---
SF_V=0.99.1
mkdir -p "$T/sf/$SF_V"
make_zip "$T/sf/$SF_V/swiftformat_linux.zip" "swiftformat_linux" '#!/bin/sh
echo "fake swiftformat linux_x64"'
make_zip "$T/sf/$SF_V/swiftformat_linux_aarch64.zip" "swiftformat_linux_aarch64" '#!/bin/sh
echo "fake swiftformat linux_arm64"'
make_zip "$T/sf/$SF_V/swiftformat.zip" "swiftformat" '#!/bin/sh
echo "fake swiftformat darwin"'
SF_LX64=$(sum "$T/sf/$SF_V/swiftformat_linux.zip")
SF_LARM=$(sum "$T/sf/$SF_V/swiftformat_linux_aarch64.zip")
SF_MAC=$(sum "$T/sf/$SF_V/swiftformat.zip")

echo "swiftformat-install.sh"
D="$(mktemp -d "$T/dest.XXXXXX")"
OUT=$(RUNNER_OS=Linux RUNNER_ARCH=X64 SWIFTFORMAT_BASE_URL="file://$T/sf" \
  bash "$SWIFTFORMAT_SCRIPT" "$SF_V" "$SF_LX64" "$SF_LARM" "$SF_MAC" "$D" 2>&1)
RC=$?
if [ "$RC" -eq 0 ] && [ "$("$D/swiftformat" --version)" = "fake swiftformat linux_x64" ]; then
  ok "Linux X64 installs swiftformat_linux as swiftformat"
else bad "SwiftFormat Linux X64: rc $RC: $OUT"; fi

D="$(mktemp -d "$T/dest.XXXXXX")"
OUT=$(RUNNER_OS=Linux RUNNER_ARCH=ARM64 SWIFTFORMAT_BASE_URL="file://$T/sf" \
  bash "$SWIFTFORMAT_SCRIPT" "$SF_V" "$SF_LX64" "$SF_LARM" "$SF_MAC" "$D" 2>&1)
RC=$?
if [ "$RC" -eq 0 ] && [ "$("$D/swiftformat" --version)" = "fake swiftformat linux_arm64" ]; then
  ok "Linux ARM64 installs swiftformat_linux_aarch64 as swiftformat"
else bad "SwiftFormat Linux ARM64: rc $RC: $OUT"; fi

D="$(mktemp -d "$T/dest.XXXXXX")"
OUT=$(RUNNER_OS=macOS RUNNER_ARCH=ARM64 SWIFTFORMAT_BASE_URL="file://$T/sf" \
  bash "$SWIFTFORMAT_SCRIPT" "$SF_V" "$SF_LX64" "$SF_LARM" "$SF_MAC" "$D" 2>&1)
RC=$?
if [ "$RC" -eq 0 ] && [ "$("$D/swiftformat" --version)" = "fake swiftformat darwin" ]; then
  ok "macOS ARM64 installs swiftformat"
else bad "SwiftFormat macOS ARM64: rc $RC: $OUT"; fi

D="$(mktemp -d "$T/dest.XXXXXX")"
OUT=$(RUNNER_OS=Windows RUNNER_ARCH=X64 SWIFTFORMAT_BASE_URL="file://$T/sf" \
  bash "$SWIFTFORMAT_SCRIPT" "$SF_V" "$SF_LX64" "$SF_LARM" "$SF_MAC" "$D" 2>&1)
RC=$?
if [ "$RC" -ne 0 ] && printf '%s' "$OUT" | grep -q "Windows X64" && [ ! -e "$D/swiftformat" ]; then
  ok "SwiftFormat rejects unsupported platform naming it"
else bad "SwiftFormat unsupported platform: rc $RC: $OUT"; fi

# --- Periphery fixtures ---
P_V=3.99.0
mkdir -p "$T/p/$P_V"
make_zip "$T/p/$P_V/periphery-${P_V}.zip" \
  "periphery" '#!/bin/sh
echo "fake periphery darwin"' \
  "libIndexStore.dylib" 'stub-dylib'
P_MAC=$(sum "$T/p/$P_V/periphery-${P_V}.zip")

echo "periphery-install.sh"
D="$(mktemp -d "$T/dest.XXXXXX")"
OUT=$(RUNNER_OS=macOS RUNNER_ARCH=ARM64 PERIPHERY_BASE_URL="file://$T/p" \
  bash "$PERIPHERY_SCRIPT" "$P_V" "$P_MAC" "$D" 2>&1)
RC=$?
if [ "$RC" -eq 0 ] && [ "$("$D/periphery" version)" = "fake periphery darwin" ] && [ -f "$D/libIndexStore.dylib" ]; then
  ok "macOS ARM64 installs periphery alongside libIndexStore.dylib"
else bad "Periphery macOS ARM64: rc $RC: $OUT"; fi

D="$(mktemp -d "$T/dest.XXXXXX")"
OUT=$(RUNNER_OS=Linux RUNNER_ARCH=X64 PERIPHERY_BASE_URL="file://$T/p" \
  bash "$PERIPHERY_SCRIPT" "$P_V" "$P_MAC" "$D" 2>&1)
RC=$?
if [ "$RC" -ne 0 ] && printf '%s' "$OUT" | grep -q "macOS" && [ ! -e "$D/periphery" ]; then
  ok "Periphery fails cleanly on Linux naming macOS requirement"
else bad "Periphery Linux rejection: rc $RC: $OUT"; fi

D="$(mktemp -d "$T/dest.XXXXXX")"
OUT=$(RUNNER_OS=macOS RUNNER_ARCH=ARM64 PERIPHERY_BASE_URL="file://$T/p" \
  bash "$PERIPHERY_SCRIPT" "$P_V" "$SL_LX64" "$D" 2>&1)
RC=$?
if [ "$RC" -ne 0 ] && [ ! -e "$D/periphery" ]; then
  ok "Periphery rejects wrong checksum"
else bad "Periphery wrong checksum: rc $RC: $OUT"; fi

for s in "$SWIFTLINT_SCRIPT" "$SWIFTFORMAT_SCRIPT" "$PERIPHERY_SCRIPT"; do
  if grep -vE '^[[:space:]]*#' "$s" | grep -qw sudo; then
    bad "$(basename "$s") uses sudo"
  else
    ok "$(basename "$s") uses no sudo"
  fi
done

# --- Real SwiftLint regression tests (config staging + ordered baseline) ---
if command -v swiftlint >/dev/null 2>&1; then
  echo "swiftlint regression checks (real binary)"

  # On macOS, /var and /tmp map to /private/var and /private/tmp, which breaks SwiftLint's
  # baseline path comparison against rootDirectory. Place the fixture under RUNNER_TEMP or HOME
  # on macOS so realpath equals path (matching real repo checkouts).
  SL_BASE="${TMPDIR:-/tmp}"
  if [ "$(uname -s)" = "Darwin" ]; then
    SL_BASE="${RUNNER_TEMP:-$HOME}"
  fi
  SL_WORK="$(mktemp -d "${SL_BASE%/}/.swiftlint-regression.XXXXXX")"
  trap 'rm -rf "$T" "$SL_WORK"' EXIT

  if [ "$(uname -s)" = "Linux" ] && [ -z "${LINUX_SOURCEKIT_LIB_PATH:-}" ]; then
    if command -v swift >/dev/null 2>&1; then
      swift_lib="$(cd "$(dirname "$(command -v swift)")/../lib" 2>/dev/null && pwd || true)"
      if [ -n "$swift_lib" ] && [ -f "$swift_lib/libsourcekitdInProc.so" ]; then
        export LINUX_SOURCEKIT_LIB_PATH="$swift_lib"
      fi
    fi
  fi

  DEFAULT_CFG="$HERE/swiftlint-default.yml"
  mkdir -p "$SL_WORK/Pods" "$SL_WORK/Sources"
  printf 'func pod(_ value: Int?) throws {\n    _ = value!\n    try? pod(value)\n}\n' > "$SL_WORK/Pods/A.swift"
  printf 'func clean(_ value: Int?) -> Int {\n    value ?? 0\n}\n' > "$SL_WORK/Sources/Good.swift"
  cat > "$SL_WORK/.swiftlint.yml" <<'YAML'
custom_rules:
  no_print:
    name: "No print"
    regex: '\bprint\('
    message: "Use Logger instead of print()"
    severity: error
YAML

  # 1. Confirm external config path misses Pods/ exclusion (reproducing the bug).
  if (cd "$SL_WORK" && swiftlint lint --config "$DEFAULT_CFG" --config .swiftlint.yml --strict --no-cache >/dev/null 2>&1); then
    bad "expected external config path to fail on Pods/A.swift (regression precondition)"
  else
    ok "external config path reproduces Pods/A.swift leakage"
  fi

  # 2. Confirm staging shared default in the working directory excludes Pods/A.swift and cleans up.
  if (
    set -euo pipefail
    cd "$SL_WORK"
    staged_cfg=""
    trap 'rm -f -- "${staged_cfg:-}"' EXIT
    staged_cfg="$(pwd -P)/$(basename "$(mktemp ./.swiftlint-frazzled-default.XXXXXX)")"
    cp "$DEFAULT_CFG" "$staged_cfg"
    swiftlint lint --config "$staged_cfg" --config .swiftlint.yml --strict --no-cache >/dev/null 2>&1
  ); then
    ok "staged default config excludes Pods/A.swift under strict lint"
  else
    bad "staged default config failed strict lint with Pods/A.swift"
  fi

  if find "$SL_WORK" -maxdepth 1 -name '.swiftlint-frazzled-default.*' | grep -q .; then
    bad "staged default config was not cleaned up"
  else
    ok "staged default config cleaned up on exit"
  fi

  # 3. Confirm local-only baseline misses shared force_unwrapping while ordered baseline covers both.
  printf 'func legacy(_ value: Int?) {\n    _ = value!\n    print(value ?? 0)\n}\n' > "$SL_WORK/Sources/Legacy.swift"
  (
    cd "$SL_WORK"
    staged_cfg=""
    trap 'rm -f -- "${staged_cfg:-}"' EXIT
    staged_cfg="$(pwd -P)/$(basename "$(mktemp ./.swiftlint-frazzled-default.XXXXXX)")"
    cp "$DEFAULT_CFG" "$staged_cfg"

    swiftlint lint --config .swiftlint.yml --no-cache --write-baseline local-only.json >/dev/null 2>&1 || true
    swiftlint lint --config "$staged_cfg" --config .swiftlint.yml --no-cache --write-baseline ordered.json >/dev/null 2>&1 || true
  )

  if grep -q 'force_unwrapping' "$SL_WORK/local-only.json"; then
    bad "local-only baseline unexpectedly included shared force_unwrapping"
  else
    ok "local-only baseline misses shared force_unwrapping"
  fi

  if grep -q 'force_unwrapping' "$SL_WORK/ordered.json" && ! grep -q 'Pods/A.swift' "$SL_WORK/ordered.json"; then
    ok "ordered baseline records shared force_unwrapping and excludes Pods/A.swift"
  else
    bad "ordered baseline missing force_unwrapping or leaked Pods/A.swift"
  fi

  # Local-only baseline must fail under ordered configs + --strict.
  if (
    cd "$SL_WORK"
    staged_cfg="$(pwd -P)/$(basename "$(mktemp ./.swiftlint-frazzled-default.XXXXXX)")"
    trap 'rm -f -- "$staged_cfg"' EXIT
    cp "$DEFAULT_CFG" "$staged_cfg"
    swiftlint lint --config "$staged_cfg" --config .swiftlint.yml --baseline local-only.json --strict --no-cache >/dev/null 2>&1
  ); then
    bad "local-only baseline unexpectedly passed strict lint under ordered configs"
  else
    ok "local-only baseline fails strict lint under ordered configs"
  fi

  # Ordered baseline must pass strict lint for recorded legacy violations.
  if (
    cd "$SL_WORK"
    staged_cfg="$(pwd -P)/$(basename "$(mktemp ./.swiftlint-frazzled-default.XXXXXX)")"
    trap 'rm -f -- "$staged_cfg"' EXIT
    cp "$DEFAULT_CFG" "$staged_cfg"
    swiftlint lint --config "$staged_cfg" --config .swiftlint.yml --baseline ordered.json --strict --no-cache >/dev/null 2>&1
  ); then
    ok "ordered baseline passes strict lint for legacy violations"
  else
    bad "ordered baseline failed strict lint for legacy violations"
  fi

  # New violation outside the ordered baseline must still fail loudly.
  printf 'func newBad(_ value: Int?) {\n    _ = value!\n}\n' > "$SL_WORK/Sources/NewBad.swift"
  if (
    cd "$SL_WORK"
    staged_cfg="$(pwd -P)/$(basename "$(mktemp ./.swiftlint-frazzled-default.XXXXXX)")"
    trap 'rm -f -- "$staged_cfg"' EXIT
    cp "$DEFAULT_CFG" "$staged_cfg"
    swiftlint lint --config "$staged_cfg" --config .swiftlint.yml --baseline ordered.json --strict --no-cache >/dev/null 2>&1
  ); then
    bad "new violation unexpectedly passed with ordered baseline"
  else
    ok "new violation fails loudly with ordered baseline"
  fi
else
  echo "  (no swiftlint on PATH: real SwiftLint regression checks skipped)"
fi

echo
if [ "$FAIL" -ne 0 ]; then echo "$PASS passed, $FAIL FAILED"; exit 1; fi
echo "$PASS passed"
