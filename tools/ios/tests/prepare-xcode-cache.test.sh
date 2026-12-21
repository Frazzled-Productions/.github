#!/usr/bin/env bash
# prepare-xcode-cache.test.sh: persistent Mac Xcode/SwiftPM cache scoping, Package.resolved
# invalidation and disk-cap pruning (100x SDLC CI improvements).
#
# Uses a stub `swift` executable and a temp directory; never touches ~/Library/Caches.

set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT="${PREPARE_CACHE_SCRIPT:-$HERE/../prepare-xcode-cache.sh}"

PASS=0; FAIL=0
ok()  { PASS=$((PASS+1)); printf '  ok: %s\n' "$1"; }
bad() { FAIL=$((FAIL+1)); printf '  FAIL: %s\n' "$1"; }

T="$(mktemp -d "${TMPDIR:-/tmp}/xcache.XXXXXX")"
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/work/Demo.xcodeproj/project.xcworkspace/xcshareddata/swiftpm" "$T/work/DemoEngine" "$T/cache"

cat > "$T/bin/swift" <<'SHIM'
#!/usr/bin/env bash
echo "${FAKE_SWIFT_VERSION:-swift-driver version: 1.120 Apple Swift version 6.2.1 (swiftlang-6.2.1.1 clang-1700.0.13.3)}"
SHIM
chmod +x "$T/bin/swift"

echo '{"pins":[{"identity":"pkg-a","state":{"version":"1.0.0"}}]}' \
  > "$T/work/Demo.xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved"

run_prep() {
  local out_file="$T/gh_out"
  : > "$out_file"
  (
    cd "$T/work" && \
    PATH="$T/bin:$PATH" GITHUB_OUTPUT="$out_file" GITHUB_REPOSITORY="Frazzled-Productions/demo-app" \
    "$@" bash "$SCRIPT" --cache-root "$T/cache" --project Demo.xcodeproj --engine-package DemoEngine
  ) > "$T/stdout" 2>&1
  RC=$?
}

get_out() {
  sed -n "s/^$1=//p" "$T/gh_out" | tail -n1
}

echo "prepare-xcode-cache.sh against: $SCRIPT"

# 1. Initial run creates Swift-version-scoped cache and writes outputs.
run_prep env
DIR1=$(get_out cache-dir)
VER1=$(get_out swift-version)
HASH1=$(get_out lockfile-hash)
if [ "$RC" -eq 0 ] && [ -d "$DIR1/DerivedData" ] && [ -d "$DIR1/SourcePackages" ] && [ -d "$DIR1/engine-build" ] && [ -d "$DIR1/CompilationCache.noindex" ]; then
  ok "creates repo and Swift-version-scoped cache folders"
else
  bad "initial run: rc=$RC dir=$DIR1 stdout=$(cat "$T/stdout")"
fi
if [ "$(get_out invalidated)" = "false" ] && [ -n "$HASH1" ] && [ "$HASH1" != "none" ]; then
  ok "initial run records lockfile hash without invalidating"
else
  bad "initial hash/invalidated: hash=$HASH1 inv=$(get_out invalidated)"
fi

# 2. Unchanged Package.resolved preserves cached files across runs.
touch "$DIR1/SourcePackages/marker" "$DIR1/DerivedData/marker" "$DIR1/engine-build/marker" "$DIR1/CompilationCache.noindex/marker"
run_prep env
if [ "$RC" -eq 0 ] && [ "$(get_out invalidated)" = "false" ] && [ -f "$DIR1/SourcePackages/marker" ] && [ -f "$DIR1/DerivedData/marker" ]; then
  ok "unchanged Package.resolved reuses SourcePackages and DerivedData"
else
  bad "reuse run: rc=$RC inv=$(get_out invalidated)"
fi

# 3. Changing Package.resolved invalidates SourcePackages, DerivedData and engine-build cleanly.
echo '{"pins":[{"identity":"pkg-a","state":{"version":"2.0.0"}}]}' \
  > "$T/work/Demo.xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved"
run_prep env
HASH2=$(get_out lockfile-hash)
if [ "$RC" -eq 0 ] && [ "$(get_out invalidated)" = "true" ] && [ "$HASH2" != "$HASH1" ] \
   && [ ! -e "$DIR1/SourcePackages/marker" ] && [ ! -e "$DIR1/DerivedData/marker" ] && [ ! -e "$DIR1/engine-build/marker" ] \
   && [ -f "$DIR1/CompilationCache.noindex/marker" ]; then
  ok "Package.resolved change clears SourcePackages, DerivedData and engine-build cleanly"
else
  bad "invalidation: rc=$RC inv=$(get_out invalidated) h1=$HASH1 h2=$HASH2 stdout=$(cat "$T/stdout")"
fi

# 4. Upgrading Swift version isolates caches in a separate toolchain folder.
run_prep env FAKE_SWIFT_VERSION="swift-driver version: 1.130 Apple Swift version 6.3.0 (swiftlang-6.3.0.1 clang-1800.0.1)"
DIR2=$(get_out cache-dir)
VER2=$(get_out swift-version)
if [ "$RC" -eq 0 ] && [ "$DIR2" != "$DIR1" ] && [ "$VER2" != "$VER1" ] && [ -d "$DIR2/SourcePackages" ]; then
  ok "different Swift version gets its own isolated cache directory"
else
  bad "swift scoping: dir1=$DIR1 dir2=$DIR2 ver1=$VER1 ver2=$VER2"
fi

# 5. Missing Package.resolved records lockfile-hash=none cleanly.
rm -f "$T/work/Demo.xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved"
run_prep env
if [ "$RC" -eq 0 ] && [ "$(get_out lockfile-hash)" = "none" ]; then
  ok "missing Package.resolved succeeds with lockfile-hash=none"
else
  bad "missing lockfile: rc=$RC hash=$(get_out lockfile-hash)"
fi

mkdir -p "$T/cache/demo-app/pure-core"
touch "$T/cache/demo-app/pure-core/live"
# 6. Disk-cap enforcement prunes obsolete Swift-version folders first.
# Use a stub `du` returning > 1 GB so we do not write gigabytes on disk in a unit test.
cat > "$T/bin/du" <<'SHIM'
#!/usr/bin/env bash
if [ -d "$2/swift-6.2.1"* ] 2>/dev/null || compgen -G "$2/swift-6.2.1*" >/dev/null 2>&1; then
  printf '2097152\t%s\n' "$2"
else
  printf '1024\t%s\n' "$2"
fi
SHIM
chmod +x "$T/bin/du"
(
  cd "$T/work" && \
  PATH="$T/bin:$PATH" GITHUB_OUTPUT="$T/gh_out" GITHUB_REPOSITORY="Frazzled-Productions/demo-app" \
  FAKE_SWIFT_VERSION="swift-driver version: 1.130 Apple Swift version 6.3.0 (swiftlang-6.3.0.1 clang-1800.0.1)" \
  bash "$SCRIPT" --cache-root "$T/cache" --cap-gb 1 --project Demo.xcodeproj --engine-package DemoEngine
) > "$T/stdout" 2>&1
RC=$?
if [ "$RC" -eq 0 ] && [ ! -d "$DIR1" ] && [ -d "$DIR2" ]; then
  ok "disk-cap pruning removes obsolete Swift-version folders while keeping the active cache"
else
  bad "disk-cap pruning: rc=$RC dir1_exists=$([ -d "$DIR1" ] && echo yes || echo no) dir2_exists=$([ -d "$DIR2" ] && echo yes || echo no)"
fi

printf '#!/bin/bash\nprintf "2097152\\tcache\\n"\n' > "$T/bin/du"
touch "$DIR2/stale"
(
  cd "$T/work" && \
  PATH="$T/bin:$PATH" GITHUB_OUTPUT="$T/gh_out" GITHUB_REPOSITORY="Frazzled-Productions/demo-app" \
  FAKE_SWIFT_VERSION="swift-driver version: 1.130 Apple Swift version 6.3.0 (swiftlang-6.3.0.1 clang-1800.0.1)" \
  bash "$SCRIPT" --cache-root "$T/cache" --cap-gb 1 --project Demo.xcodeproj --engine-package DemoEngine
) > "$T/stdout" 2>&1
RC=$?
if [ "$RC" -eq 0 ] && [ ! -f "$DIR2/stale" ] && [ -d "$DIR2/SourcePackages" ] && [ -f "$T/cache/demo-app/pure-core/live" ]; then
  ok "over-cap active folder rebuilt without removing pure-core"
else
  bad "active cache reset or pure-core preservation failed"
fi

echo
if [ "$FAIL" -ne 0 ]; then echo "$PASS passed, $FAIL FAILED"; exit 1; fi
echo "$PASS passed"
