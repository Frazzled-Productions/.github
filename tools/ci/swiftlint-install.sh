#!/usr/bin/env bash
#
# swiftlint-install.sh <version> <sha256-linux-x64> <sha256-linux-arm64> <sha256-darwin> <dest-dir>:
# install the pinned SwiftLint release for this runner into <dest-dir>, after checking the zip's
# SHA-256. Used by swiftlint.yml so one shared lint runs on hosted Linux and on macOS runners.
# No sudo: <dest-dir> is the job's temp folder.
#
# On Linux, SwiftLint ships both a dynamically linked `swiftlint` and a statically linked
# `swiftlint-static`; this installs `swiftlint-static` as `<dest-dir>/swiftlint` so it runs on
# minimal Linux images without requiring libswiftCore on LD_LIBRARY_PATH (SourceKit is still loaded
# dynamically via LINUX_SOURCEKIT_LIB_PATH when present).
#
# SWIFTLINT_BASE_URL overrides the release download URL, for tests.
# Tests: tools/ci/test-code-quality-installers.sh.

set -euo pipefail

version="${1:?usage: swiftlint-install.sh <version> <sha256-linux-x64> <sha256-linux-arm64> <sha256-darwin> <dest-dir>}"
sum_linux_x64="${2:?missing the linux_amd64 checksum}"
sum_linux_arm64="${3:?missing the linux_arm64 checksum}"
sum_darwin="${4:?missing the darwin checksum}"
dest="${5:?missing the destination folder}"
base="${SWIFTLINT_BASE_URL:-https://github.com/realm/SwiftLint/releases/download}"

case "${RUNNER_OS:-}/${RUNNER_ARCH:-}" in
  Linux/X64)
    archive="swiftlint_linux_amd64.zip"
    binary="swiftlint-static"
    sum="$sum_linux_x64"
    ;;
  Linux/ARM64)
    archive="swiftlint_linux_arm64.zip"
    binary="swiftlint-static"
    sum="$sum_linux_arm64"
    ;;
  macOS/ARM64|macOS/X64)
    archive="portable_swiftlint.zip"
    binary="swiftlint"
    sum="$sum_darwin"
    ;;
  *)
    echo "::error::No pinned SwiftLint binary for ${RUNNER_OS:-unknown OS} ${RUNNER_ARCH:-unknown architecture}; supported platforms are Linux X64, Linux ARM64, macOS ARM64 and macOS X64."
    exit 1
    ;;
esac

mkdir -p "$dest"
work="$(mktemp -d "${dest%/}/swiftlint-download.XXXXXX")"
trap 'rm -rf "$work"' EXIT

curl -sSfL --retry 3 --retry-all-errors --connect-timeout 20 --max-time 120 \
  "${base}/${version}/${archive}" -o "${work}/${archive}" \
  || { echo "::error::SwiftLint ${version} download failed: ${base}/${version}/${archive}"; exit 1; }
(cd "$work" && echo "${sum}  ${archive}" | shasum -a 256 -c -) \
  || { echo "::error::SwiftLint ${version} download does not match its pinned SHA-256."; exit 1; }

unzip -q -o "${work}/${archive}" "$binary" -d "$work/extracted"
mv "${work}/extracted/${binary}" "${dest%/}/swiftlint"
chmod +x "${dest%/}/swiftlint"
"${dest%/}/swiftlint" version
