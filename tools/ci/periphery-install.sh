#!/usr/bin/env bash
#
# periphery-install.sh <version> <sha256-darwin> <dest-dir>: install the pinned Periphery release
# for macOS into <dest-dir>, after checking the zip's SHA-256. Keeps libIndexStore.dylib alongside
# the periphery executable as required by the release bundle. No sudo: <dest-dir> is the job's temp
# folder.
#
# PERIPHERY_BASE_URL overrides the release download URL, for tests.
# Tests: tools/ci/test-code-quality-installers.sh.

set -euo pipefail

version="${1:?usage: periphery-install.sh <version> <sha256-darwin> <dest-dir>}"
sum_darwin="${2:?missing the darwin checksum}"
dest="${3:?missing the destination folder}"
base="${PERIPHERY_BASE_URL:-https://github.com/peripheryapp/periphery/releases/download}"

case "${RUNNER_OS:-}/${RUNNER_ARCH:-}" in
  macOS/ARM64|macOS/X64)
    archive="periphery-${version}.zip"
    sum="$sum_darwin"
    ;;
  *)
    echo "::error::No pinned Periphery binary for ${RUNNER_OS:-unknown OS} ${RUNNER_ARCH:-unknown architecture}; Periphery prebuilt releases require macOS (ARM64 or X64)."
    exit 1
    ;;
esac

mkdir -p "$dest"
work="$(mktemp -d "${dest%/}/periphery-download.XXXXXX")"
trap 'rm -rf "$work"' EXIT

curl -sSfL --retry 3 --retry-all-errors --connect-timeout 20 --max-time 120 \
  "${base}/${version}/${archive}" -o "${work}/${archive}" \
  || { echo "::error::Periphery ${version} download failed: ${base}/${version}/${archive}"; exit 1; }
(cd "$work" && echo "${sum}  ${archive}" | shasum -a 256 -c -) \
  || { echo "::error::Periphery ${version} download does not match its pinned SHA-256."; exit 1; }

unzip -q -o "${work}/${archive}" periphery libIndexStore.dylib -d "$work/extracted"
mv "${work}/extracted/periphery" "${dest%/}/periphery"
mv "${work}/extracted/libIndexStore.dylib" "${dest%/}/libIndexStore.dylib"
chmod +x "${dest%/}/periphery"
"${dest%/}/periphery" version
