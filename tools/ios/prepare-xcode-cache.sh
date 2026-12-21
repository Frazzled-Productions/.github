#!/usr/bin/env bash
#
# prepare-xcode-cache.sh: prepare and validate persistent Mac Xcode / SwiftPM caches outside the
# workspace (actions/checkout runs git clean -ffdx, so in-workspace caches are wiped every run).
#
# Scopes caches by repository name AND Swift toolchain version:
#   <cache-root>/<repo>/<swift-slug>/
#     DerivedData/
#     SourcePackages/
#     engine-build/
#     CompilationCache.noindex/
#     .package-resolved.sha256
#
# Invalidation and hygiene:
#   - When any tracked Package.resolved changes, SourcePackages/, DerivedData/ and engine-build/
#     are cleared so stale package checkouts or module graphs never leak across dependency bumps.
#   - When the repo's total cache folder exceeds --cap-gb, obsolete Swift-version folders are
#     removed first; if the active folder is still over the cap, it is cleared whole.
#
# Writes outputs to $GITHUB_OUTPUT when set, and prints a concise summary.
# Tests: tools/ios/tests/prepare-xcode-cache.test.sh.

set -euo pipefail

repo="${GITHUB_REPOSITORY#*/}"
cache_root=""
cap_gb=20
project=""
engine_package=""
swift_version_override=""
declare -a extra_lockfiles=()

while [ "$#" -gt 0 ]; do
  case "$1" in
    --repo) repo="${2:-}"; shift 2 ;;
    --cache-root) cache_root="${2:-}"; shift 2 ;;
    --cap-gb) cap_gb="${2:-20}"; shift 2 ;;
    --project) project="${2:-}"; shift 2 ;;
    --engine-package) engine_package="${2:-}"; shift 2 ;;
    --lockfile) extra_lockfiles+=("${2:-}"); shift 2 ;;
    --swift-version) swift_version_override="${2:-}"; shift 2 ;;
    *)
      echo "::error::Unknown argument to prepare-xcode-cache.sh: $1" >&2
      exit 2
      ;;
  esac
done

if [ -z "$repo" ]; then
  echo "::error::prepare-xcode-cache.sh requires --repo or GITHUB_REPOSITORY." >&2
  exit 2
fi

if ! [[ "$cap_gb" =~ ^[0-9]+$ ]] || [ "$cap_gb" -lt 1 ]; then
  echo "::error::--cap-gb must be a positive integer, got '$cap_gb'." >&2
  exit 2
fi

# Resolve Swift toolchain version into a filesystem-safe slug so Xcode/Swift upgrades start clean.
if [ -n "$swift_version_override" ]; then
  swift_raw="$swift_version_override"
else
  swift_raw=$(swift --version 2>/dev/null | head -n1 || echo "swift-unknown")
fi

swift_slug=$(printf '%s\n' "$swift_raw" | python3 -c '
import hashlib, re, sys
raw = sys.stdin.read().strip()
m = re.search(r"Swift version ([0-9]+(?:\.[0-9]+)*)", raw)
tag = re.search(r"\(([^)]+)\)", raw)
if m:
    ver = m.group(1)
    suffix = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8] if tag else ""
    slug = f"swift-{ver}" + (f"-{suffix}" if suffix else "")
else:
    slug = "swift-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
print(re.sub(r"[^A-Za-z0-9._-]", "-", slug))
')

# Collect candidate Package.resolved files in deterministic order.
declare -a candidates=()
if [ -n "$project" ]; then
  candidates+=("$project/project.xcworkspace/xcshareddata/swiftpm/Package.resolved")
fi
if [ -n "$engine_package" ]; then
  candidates+=("$engine_package/Package.resolved")
fi
candidates+=("Package.resolved")
if [ "${#extra_lockfiles[@]}" -gt 0 ]; then
  for lf in "${extra_lockfiles[@]}"; do
    [ -n "$lf" ] && candidates+=("$lf")
  done
fi

# Compute a single SHA-256 fingerprint across all existing lockfiles (sorted, deduplicated).
lockfile_hash=$(python3 - "${candidates[@]}" <<'PY'
import hashlib, os, sys

seen = set()
files = []
for p in sys.argv[1:]:
    norm = os.path.normpath(p)
    if norm not in seen and os.path.isfile(norm):
        seen.add(norm)
        files.append(norm)
files.sort()

if not files:
    print("none")
    sys.exit(0)

h = hashlib.sha256()
for path in files:
    h.update(path.encode("utf-8"))
    h.update(b"\0")
    with open(path, "rb") as fh:
        h.update(fh.read())
    h.update(b"\0")
print(h.hexdigest())
PY
)

base_root="${cache_root:-$HOME/Library/Caches/frazzled-ci}"
repo_dir="${base_root%/}/${repo}"
cache_dir="${repo_dir}/${swift_slug}"
cap_kb=$(( cap_gb * 1024 * 1024 ))

mkdir -p "$cache_dir"

# Enforce the per-repo disk cap: prune obsolete Swift-version folders first, then wipe active if needed.
total_kb=$(du -sk "$repo_dir" | cut -f1)
if [ "$total_kb" -gt "$cap_kb" ]; then
  for sibling in "$repo_dir"/*; do
    [ -d "$sibling" ] || continue
    [ "$sibling" != "$repo_dir/pure-core" ] || continue  # Legacy light runner cache
    if [ "$(basename "$sibling")" != "$swift_slug" ]; then
      echo "::notice::Pruning obsolete Swift toolchain cache folder $sibling to stay under the ${cap_gb} GB cap."
      rm -rf "${sibling:?}"
    fi
  done
  total_kb=$(du -sk "$repo_dir" | cut -f1)
  if [ "$total_kb" -gt "$cap_kb" ]; then
    echo "::notice::$cache_dir is $(( total_kb / 1024 / 1024 )) GB, over the ${cap_gb} GB cap; starting it afresh."
    rm -rf "${cache_dir:?}" && mkdir -p "$cache_dir"
  fi
fi

# Invalidate SwiftPM and DerivedData when Package.resolved changed.
stamp_file="${cache_dir}/.package-resolved.sha256"
invalidated="false"
if [ -f "$stamp_file" ]; then
  prev_hash=$(cat "$stamp_file" 2>/dev/null || true)
  if [ "$prev_hash" != "$lockfile_hash" ]; then
    echo "::notice::Package.resolved changed (${prev_hash:0:12} -> ${lockfile_hash:0:12}); clearing SourcePackages, DerivedData and engine-build in $cache_dir."
    rm -rf "${cache_dir}/SourcePackages" "${cache_dir}/DerivedData" "${cache_dir}/engine-build"
    invalidated="true"
  fi
fi
printf '%s\n' "$lockfile_hash" > "$stamp_file"

derived_data="${cache_dir}/DerivedData"
source_packages="${cache_dir}/SourcePackages"
engine_build="${cache_dir}/engine-build"
compilation_cache="${cache_dir}/CompilationCache.noindex"
mkdir -p "$derived_data" "$source_packages" "$engine_build" "$compilation_cache"

xcodebuild_args="-derivedDataPath ${derived_data} -clonedSourcePackagesDirPath ${source_packages} COMPILATION_CACHE_ENABLE_CACHING=YES COMPILATION_CACHE_CAS_PATH=${compilation_cache}"
swift_args="--scratch-path ${engine_build}"

final_kb=$(du -sk "$cache_dir" | cut -f1)
echo "Build caches: ${cache_dir} ($(( final_kb / 1024 )) MB, toolchain=${swift_slug}, lockfile=${lockfile_hash:0:12}, invalidated=${invalidated})"

if [ -n "${GITHUB_OUTPUT:-}" ]; then
  {
    printf 'dir=%s\n' "$cache_dir"
    printf 'cache-dir=%s\n' "$cache_dir"
    printf 'derived-data-path=%s\n' "$derived_data"
    printf 'source-packages-path=%s\n' "$source_packages"
    printf 'engine-build-path=%s\n' "$engine_build"
    printf 'compilation-cache-path=%s\n' "$compilation_cache"
    printf 'swift-version=%s\n' "$swift_slug"
    printf 'lockfile-hash=%s\n' "$lockfile_hash"
    printf 'invalidated=%s\n' "$invalidated"
    printf 'xcodebuild-cache-args=%s\n' "$xcodebuild_args"
    printf 'swift-cache-args=%s\n' "$swift_args"
  } >> "$GITHUB_OUTPUT"
fi
