#!/usr/bin/env bash
# run-sim-tests.test.sh: verifies tools/ios/run-sim-tests.sh orchestrates reap before/after,
# host build lock, preboot, cache flags and single flake retry without hiding real failures.

set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT="${RUN_SIM_TESTS_SCRIPT:-$HERE/../run-sim-tests.sh}"

PASS=0; FAIL=0
ok()  { PASS=$((PASS+1)); printf '  ok: %s\n' "$1"; }
bad() { FAIL=$((FAIL+1)); printf '  FAIL: %s\n' "$1"; }

T="$(mktemp -d "${TMPDIR:-/tmp}/runsim.XXXXXX")"
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/tools"

UDID=11111111-2222-4333-8444-555555555555

# Stub ci-sim.sh in $T/tools; reuse real retry-test-on-launch-failure.sh and with-build-lock.sh.
cp "$HERE/../retry-test-on-launch-failure.sh" "$HERE/../with-build-lock.sh" "$T/tools/"
cat > "$T/tools/ci-sim.sh" <<SHIM
#!/usr/bin/env bash
echo "ci-sim \$*" >> "$T/trace"
if [ "\$1" = "preboot" ]; then
  echo "$UDID"
fi
exit 0
SHIM
cat > "$T/bin/xcrun" <<SHIM
#!/usr/bin/env bash
echo "xcrun \$*" >> "$T/trace"
exit 0
SHIM
cat > "$T/build-lock.sh" <<SHIM
#!/usr/bin/env bash
echo "lock \$*" >> "$T/trace"
while [ "\$1" != "--" ]; do shift; done
shift
"\$@"
SHIM
cat > "$T/bin/xcodebuild" <<SHIM
#!/usr/bin/env bash
n=\$(( \$(cat "$T/attempts" 2>/dev/null || echo 0) + 1 ))
echo "\$n" > "$T/attempts"
echo "xcodebuild \$*" >> "$T/trace"
if [ -f "$T/mode" ] && [ "\$(cat "$T/mode")" = "flake-once" ] && [ "\$n" -eq 1 ]; then
  echo "Timed out waiting for simulator to boot"
  exit 65
fi
if [ -f "$T/mode" ] && [ "\$(cat "$T/mode")" = "real-fail" ]; then
  echo "error: -[AppTests testBroken] : XCTAssertEqual failed"
  exit 65
fi
echo "Test run passed"
exit 0
SHIM
chmod +x "$T/tools/"* "$T/bin/"* "$T/build-lock.sh"

reset_case() {
  rm -f "$T/trace" "$T/attempts" "$T/mode"
}

echo "run-sim-tests.sh against: $SCRIPT"

# 1. Green run passes cache flags, runs reap before and after, and uses host build lock.
reset_case
IOS_TOOLS="$T/tools" BUILD_LOCK_SCRIPT="$T/build-lock.sh" GITHUB_REPOSITORY="Frazzled-Productions/demo" \
  PATH="$T/bin:$PATH" bash "$SCRIPT" \
    --project Demo.xcodeproj --scheme Demo --simulator "iPhone 18 Pro" \
    --derived-data-path "$T/dd" --source-packages-path "$T/sp" --compilation-cache-path "$T/cc" \
    --test-plan FastPlan --only-testing "DemoTests/SuiteA DemoTests/SuiteB" > "$T/out" 2>&1
RC=$?
if [ "$RC" -eq 0 ] \
   && [ "$(grep -c '^ci-sim reap$' "$T/trace")" -eq 2 ] \
   && grep -q '^lock run --label demo Demo tests -- ' "$T/trace" \
   && grep -q -- "-derivedDataPath $T/dd" "$T/trace" \
   && grep -q -- "-clonedSourcePackagesDirPath $T/sp" "$T/trace" \
   && grep -q -- "COMPILATION_CACHE_CAS_PATH=$T/cc" "$T/trace" \
   && grep -q -- "-testPlan FastPlan" "$T/trace" \
   && grep -q -- "-only-testing:DemoTests/SuiteA -only-testing:DemoTests/SuiteB" "$T/trace"; then
  ok "green run wraps locked preboot + xcodebuild with cache/plan flags and reaps before and after"
else
  bad "green run: rc=$RC trace=$(cat "$T/trace" 2>/dev/null)"
fi

# 2. Transient simulator boot timeout retries once and succeeds.
reset_case
echo "flake-once" > "$T/mode"
IOS_TOOLS="$T/tools" BUILD_LOCK_SCRIPT="$T/build-lock.sh" GITHUB_REPOSITORY="Frazzled-Productions/demo" \
  PATH="$T/bin:$PATH" bash "$SCRIPT" --workspace Demo.xcworkspace --scheme Demo > "$T/out" 2>&1
RC=$?
if [ "$RC" -eq 0 ] && [ "$(cat "$T/attempts")" -eq 2 ] && grep -q -- "-workspace Demo.xcworkspace" "$T/trace"; then
  ok "transient simulator boot timeout retries once cleanly with --workspace"
else
  bad "flake-once: rc=$RC attempts=$(cat "$T/attempts" 2>/dev/null) out=$(cat "$T/out")"
fi

# 3. Real test failure fails immediately without retry and still runs reap-after.
reset_case
echo "real-fail" > "$T/mode"
IOS_TOOLS="$T/tools" BUILD_LOCK_SCRIPT="$T/build-lock.sh" GITHUB_REPOSITORY="Frazzled-Productions/demo" \
  PATH="$T/bin:$PATH" bash "$SCRIPT" --project Demo.xcodeproj --scheme Demo --use-build-lock false > "$T/out" 2>&1
RC=$?
if [ "$RC" -eq 65 ] && [ "$(cat "$T/attempts")" -eq 1 ] && [ "$(grep -c '^ci-sim reap$' "$T/trace")" -eq 2 ] \
   && ! grep -q '^lock ' "$T/trace"; then
  ok "real test failure fails immediately without retry and still reaps afterwards"
else
  bad "real-fail: rc=$RC attempts=$(cat "$T/attempts" 2>/dev/null) trace=$(cat "$T/trace" 2>/dev/null)"
fi

echo
if [ "$FAIL" -ne 0 ]; then echo "$PASS passed, $FAIL FAILED"; exit 1; fi
echo "$PASS passed"
