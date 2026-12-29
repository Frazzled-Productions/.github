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

echo
if [ "$FAIL" -ne 0 ]; then echo "$PASS passed, $FAIL FAILED"; exit 1; fi
echo "$PASS passed"
