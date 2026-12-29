#!/usr/bin/env bash
#
# swiftformat-install.sh <version> <sha256-linux-x64> <sha256-linux-arm64> <sha256-darwin> <dest-dir>:
# install the pinned SwiftFormat release for this runner into <dest-dir>, after checking the zip's
# SHA-256. Used by swiftformat.yml so one shared formatting check runs on hosted Linux and on macOS
# runners. No sudo: <dest-dir> is the job's temp folder.
#
# SWIFTFORMAT_BASE_URL overrides the release download URL, for tests.
# Tests: tools/ci/test-code-quality-installers.sh.

set -euo pipefail

version="${1:?usage: swiftformat-install.sh <version> <sha256-linux-x64> <sha256-linux-arm64> <sha256-darwin> <dest-dir>}"
sum_linux_x64="${2:?missing the linux_x64 checksum}"
sum_linux_arm64="${3:?missing the linux_arm64 checksum}"
sum_darwin="${4:?missing the darwin checksum}"
dest="${5:?missing the destination folder}"
base="${SWIFTFORMAT_BASE_URL:-https://github.com/swiftformat/SwiftFormat/releases/download}"

case "${RUNNER_OS:-}/${RUNNER_ARCH:-}" in
  Linux/X64)
    archive="swiftformat_linux.zip"
    binary="swiftformat_linux"
    sum="$sum_linux_x64"
    ;;
  Linux/ARM64)
    archive="swiftformat_linux_aarch64.zip"
    binary="swiftformat_linux_aarch64"
    sum="$sum_linux_arm64"
    ;;
  macOS/ARM64|macOS/X64)
    archive="swiftformat.zip"
    binary="swiftformat"
    sum="$sum_darwin"
    ;;
  *)
    echo "::error::No pinned SwiftFormat binary for ${RUNNER_OS:-unknown OS} ${RUNNER_ARCH:-unknown architecture}; supported platforms are Linux X64, Linux ARM64, macOS ARM64 and macOS X64."
    exit 1
    ;;
esac

mkdir -p "$dest"
work="$(mktemp -d "${dest%/}/swiftformat-download.XXXXXX")"
trap 'rm -rf "$work"' EXIT

curl -sSfL --retry 3 --retry-all-errors --connect-timeout 20 --max-time 120 \
  "${base}/${version}/${archive}" -o "${work}/${archive}" \
  || { echo "::error::SwiftFormat ${version} download failed: ${base}/${version}/${archive}"; exit 1; }
(cd "$work" && echo "${sum}  ${archive}" | shasum -a 256 -c -) \
  || { echo "::error::SwiftFormat ${version} download does not match its pinned SHA-256."; exit 1; }

unzip -q -o "${work}/${archive}" "$binary" -d "$work/extracted"
mv "${work}/extracted/${binary}" "${dest%/}/swiftformat"
chmod +x "${dest%/}/swiftformat"
"${dest%/}/swiftformat" --version
