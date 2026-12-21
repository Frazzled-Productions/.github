#!/usr/bin/env bash
#
# run-sim-tests.sh: run xcodebuild test on a repo's dedicated CI simulator with reap before/after,
# optional host build lock, persistent cache flags and a single clean auto-retry for transient
# simulator boot/launch infrastructure flakes.
#
# Used by actions/mac-xcode-sim-test so custom Mac Xcode callers (such as koinori) can share the
# same simulator hygiene and flake retry without duplicating shell scripts.
# Tests: tools/ios/tests/run-sim-tests.test.sh.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IOS_TOOLS="${IOS_TOOLS:-$HERE}"

project=""
workspace=""
scheme=""
simulator="iPhone 18 Pro"
ci_sim_name="${CI_SIMULATOR_NAME:-}"
allowance="120"
derived_data=""
source_packages=""
compilation_cache=""
result_bundle=""
test_plan=""
only_testing=""
use_lock="true"
lock_label=""
code_signing_allowed="NO"

while [ "$#" -gt 0 ]; do
  case "$1" in
    --project) project="${2:-}"; shift 2 ;;
    --workspace) workspace="${2:-}"; shift 2 ;;
    --scheme) scheme="${2:-}"; shift 2 ;;
    --simulator) simulator="${2:-}"; shift 2 ;;
    --ci-simulator-name) ci_sim_name="${2:-}"; shift 2 ;;
    --test-time-allowance) allowance="${2:-120}"; shift 2 ;;
    --derived-data-path) derived_data="${2:-}"; shift 2 ;;
    --source-packages-path) source_packages="${2:-}"; shift 2 ;;
    --compilation-cache-path) compilation_cache="${2:-}"; shift 2 ;;
    --result-bundle-path) result_bundle="${2:-}"; shift 2 ;;
    --test-plan) test_plan="${2:-}"; shift 2 ;;
    --only-testing) only_testing="${2:-}"; shift 2 ;;
    --use-build-lock) use_lock="${2:-true}"; shift 2 ;;
    --lock-label) lock_label="${2:-}"; shift 2 ;;
    --code-signing-allowed) code_signing_allowed="${2:-NO}"; shift 2 ;;
    *)
      echo "::error::Unknown argument to run-sim-tests.sh: $1" >&2
      exit 2
      ;;
  esac
done

if [ -z "$scheme" ]; then
  echo "::error::run-sim-tests.sh requires --scheme." >&2
  exit 2
fi
if [ -z "$project" ] && [ -z "$workspace" ]; then
  echo "::error::run-sim-tests.sh requires --project or --workspace." >&2
  exit 2
fi
if [ -n "$project" ] && [ -n "$workspace" ]; then
  echo "::error::Pass only one of --project or --workspace." >&2
  exit 2
fi

export CI_SIMULATOR_NAME="$ci_sim_name"
label="${lock_label:-${GITHUB_REPOSITORY#*/} ${scheme} tests}"

cleanup() {
  bash "$IOS_TOOLS/ci-sim.sh" reap || true
}
trap cleanup EXIT

bash "$IOS_TOOLS/ci-sim.sh" reap

run_locked() {
  local udid
  udid=$(bash "$IOS_TOOLS/ci-sim.sh" preboot "$simulator" | tail -n1)
  local -a cmd=(xcodebuild test)
  if [ -n "$project" ]; then
    cmd+=(-project "$project")
  else
    cmd+=(-workspace "$workspace")
  fi
  cmd+=(-scheme "$scheme" -destination "platform=iOS Simulator,id=$udid" -parallel-testing-enabled NO)
  cmd+=(-test-timeouts-enabled YES -default-test-execution-time-allowance "$allowance")
  [ -n "$derived_data" ] && cmd+=(-derivedDataPath "$derived_data")
  [ -n "$source_packages" ] && cmd+=(-clonedSourcePackagesDirPath "$source_packages")
  [ -n "$result_bundle" ] && cmd+=(-resultBundlePath "$result_bundle")
  [ -n "$test_plan" ] && cmd+=(-testPlan "$test_plan")
  if [ -n "$only_testing" ]; then
    local item
    for item in $only_testing; do
      cmd+=(-only-testing:"$item")
    done
  fi
  if [ -n "$compilation_cache" ]; then
    cmd+=(COMPILATION_CACHE_ENABLE_CACHING=YES "COMPILATION_CACHE_CAS_PATH=$compilation_cache")
  fi
  cmd+=("CODE_SIGNING_ALLOWED=$code_signing_allowed" -quiet)
  bash "$IOS_TOOLS/retry-test-on-launch-failure.sh" "$udid" "${cmd[@]}"
}

if [ "$use_lock" = "true" ]; then
  # Pass all options cleanly via exported environment variables to avoid quoting hazards.
  export RST_IOS_TOOLS="$IOS_TOOLS" RST_PROJECT="$project" RST_WORKSPACE="$workspace" \
    RST_SCHEME="$scheme" RST_SIMULATOR="$simulator" RST_ALLOWANCE="$allowance" \
    RST_DERIVED_DATA="$derived_data" RST_SOURCE_PACKAGES="$source_packages" \
    RST_COMPILATION_CACHE="$compilation_cache" RST_RESULT_BUNDLE="$result_bundle" \
    RST_TEST_PLAN="$test_plan" RST_ONLY_TESTING="$only_testing" \
    RST_CODE_SIGNING="$code_signing_allowed"
  bash "$IOS_TOOLS/with-build-lock.sh" --label "$label" -- bash -c '
    set -euo pipefail
    udid=$(bash "$RST_IOS_TOOLS/ci-sim.sh" preboot "$RST_SIMULATOR" | tail -n1)
    cmd=(xcodebuild test)
    if [ -n "$RST_PROJECT" ]; then
      cmd+=(-project "$RST_PROJECT")
    else
      cmd+=(-workspace "$RST_WORKSPACE")
    fi
    cmd+=(-scheme "$RST_SCHEME" -destination "platform=iOS Simulator,id=$udid" -parallel-testing-enabled NO)
    cmd+=(-test-timeouts-enabled YES -default-test-execution-time-allowance "$RST_ALLOWANCE")
    [ -n "$RST_DERIVED_DATA" ] && cmd+=(-derivedDataPath "$RST_DERIVED_DATA")
    [ -n "$RST_SOURCE_PACKAGES" ] && cmd+=(-clonedSourcePackagesDirPath "$RST_SOURCE_PACKAGES")
    [ -n "$RST_RESULT_BUNDLE" ] && cmd+=(-resultBundlePath "$RST_RESULT_BUNDLE")
    [ -n "$RST_TEST_PLAN" ] && cmd+=(-testPlan "$RST_TEST_PLAN")
    if [ -n "$RST_ONLY_TESTING" ]; then
      for item in $RST_ONLY_TESTING; do
        cmd+=(-only-testing:"$item")
      done
    fi
    if [ -n "$RST_COMPILATION_CACHE" ]; then
      cmd+=(COMPILATION_CACHE_ENABLE_CACHING=YES "COMPILATION_CACHE_CAS_PATH=$RST_COMPILATION_CACHE")
    fi
    cmd+=("CODE_SIGNING_ALLOWED=$RST_CODE_SIGNING" -quiet)
    bash "$RST_IOS_TOOLS/retry-test-on-launch-failure.sh" "$udid" "${cmd[@]}"
  '
else
  run_locked
fi
