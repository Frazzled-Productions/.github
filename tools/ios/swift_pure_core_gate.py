#!/usr/bin/env python3
"""Fast pure-core Swift test gate (100x SDLC CI split).

Runs `swift build --build-tests` followed by `swift test --skip-build` on a pure-Swift package on
lightweight or Linux runners without touching Mac Xcode runners or the host build lock. Separating
build from test execution keeps the timing budget focused on actual test runtime rather than cold
compilation, while optionally timing an invariant/property test subset on its own ceiling.

Tests: tools/ios/test_swift_pure_core_gate.py.
"""
import argparse
import contextlib
import fcntl
import hashlib
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import time


def parse_swift_version(raw):
    """Turn `swift --version` output into a filesystem-safe toolchain slug."""
    first = (raw or "").strip().splitlines()[0] if (raw or "").strip() else "swift-unknown"
    m = re.search(r"Swift version ([0-9]+(?:\.[0-9]+)*)", first)
    tag = re.search(r"\(([^)]+)\)", first)
    if m:
        ver = m.group(1)
        suffix = hashlib.sha256(first.encode("utf-8")).hexdigest()[:8] if tag else ""
        slug = f"swift-{ver}" + (f"-{suffix}" if suffix else "")
    else:
        slug = "swift-" + hashlib.sha256(first.encode("utf-8")).hexdigest()[:12]
    return re.sub(r"[^A-Za-z0-9._-]", "-", slug)


def lockfile_fingerprint(package_path):
    """Deterministic SHA-256 across Package.resolved files relevant to the package."""
    pkg = pathlib.Path(package_path)
    candidates = [pkg / "Package.resolved", pathlib.Path("Package.resolved")]
    seen = set()
    files = []
    for p in candidates:
        norm = os.path.normpath(str(p))
        if norm not in seen and os.path.isfile(norm):
            seen.add(norm)
            files.append(norm)
    files.sort()
    if not files:
        return "none"
    h = hashlib.sha256()
    for path in files:
        h.update(path.encode("utf-8"))
        h.update(b"\0")
        with open(path, "rb") as fh:
            h.update(fh.read())
        h.update(b"\0")
    return h.hexdigest()


def dir_size_bytes(path):
    total = 0
    for root, _, filenames in os.walk(path):
        for name in filenames:
            fp = os.path.join(root, name)
            try:
                if not os.path.islink(fp):
                    total += os.path.getsize(fp)
            except OSError:
                pass
    return total


@contextlib.contextmanager
def prepare_scratch_cache(cache_root, repo, package_path, swift_slug, lock_hash, cap_gb):
    """Prepare a toolchain- and lockfile-scoped scratch directory outside the workspace."""
    pkg_slug = re.sub(r"[^A-Za-z0-9._-]+", "-", str(package_path).strip("./") or "root")
    base = pathlib.Path(cache_root) / ".pure-core" / repo / pkg_slug
    base.mkdir(parents=True, exist_ok=True)
    # Hold the package lock across pruning, compilation and both --skip-build runs.
    with (base / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        active = base / f"{swift_slug}-{lock_hash}"
        cap_bytes = int(cap_gb) * 1024**3
        if cap_bytes > 0 and dir_size_bytes(base) > cap_bytes:
            for sibling in base.glob("swift-*"):
                if sibling.is_dir() and sibling != active:
                    shutil.rmtree(sibling)
            if active.exists() and dir_size_bytes(base) > cap_bytes:
                shutil.rmtree(active)
        active.mkdir(exist_ok=True)
        yield active


def parse_extra_args(raw):
    """Safely split optional extra flags without shell evaluation."""
    if not raw or not raw.strip():
        return []
    if any(ch in raw for ch in ("\n", "\r", "\0")):
        raise ValueError("swift-test-args must be a single line without control characters.")
    tokens = shlex.split(raw)
    for tok in tokens:
        if any(bad in tok for bad in (";", "|", "&", "`", "$(")):
            raise ValueError(f"Unsafe shell metacharacter in swift-test-args token: {tok!r}")
    return tokens


def run_timed(cmd, clock=time.monotonic):
    """Run `cmd`, streaming stdout/stderr, and return (returncode, elapsed_seconds)."""
    print("+", " ".join(shlex.quote(c) for c in cmd), flush=True)
    start = clock()
    proc = subprocess.run(cmd)
    elapsed = max(0.0, clock() - start)
    return proc.returncode, elapsed


def write_outputs(outputs):
    out_path = os.environ.get("GITHUB_OUTPUT")
    if not out_path:
        return
    with open(out_path, "a", encoding="utf-8") as fh:
        for k, v in outputs.items():
            fh.write(f"{k}={v}\n")


def write_summary(rows, status_line):
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    lines = [
        "### Pure-core Swift gate",
        "",
        "| Stage | Duration | Budget | Status |",
        "|---|---:|---:|---|",
    ]
    for stage, secs, budget, status in rows:
        budget_text = f"<= {budget:g}s" if budget and budget > 0 else "none"
        lines.append(f"| {stage} | {secs:.2f}s | {budget_text} | {status} |")
    lines.append("")
    lines.append(status_line)
    lines.append("")
    with open(summary_path, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


def default_cache_root():
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Caches/frazzled-ci")
    return os.path.expanduser("~/.cache/frazzled-ci")


def main(argv=None, clock=time.monotonic):
    ap = argparse.ArgumentParser(description="Run pure-core Swift tests with timing budgets.")
    ap.add_argument("--package-path", required=True)
    ap.add_argument("--filter", default="")
    ap.add_argument("--invariant-filter", default="")
    ap.add_argument("--max-test-seconds", type=float, default=60.0)
    ap.add_argument("--invariant-max-seconds", type=float, default=30.0)
    ap.add_argument("--strict-timing", default="true")
    ap.add_argument("--parallel", default="true")
    ap.add_argument("--extra-args", default="")
    ap.add_argument("--persistent-cache", default="true")
    ap.add_argument("--cache-root", default="")
    ap.add_argument("--cache-cap-gb", type=int, default=10)
    ap.add_argument("--scratch-path", default="")
    ap.add_argument("--repo", default="")
    args = ap.parse_args(argv)

    pkg_dir = pathlib.Path(args.package_path)
    if not (pkg_dir / "Package.swift").is_file():
        print(f"::error::No Package.swift found under package-path '{args.package_path}'.")
        return 1

    try:
        extra_args = parse_extra_args(args.extra_args)
    except ValueError as exc:
        print(f"::error::{exc}")
        return 2

    try:
        ver_proc = subprocess.run(["swift", "--version"], capture_output=True, text=True, check=True)
    except (FileNotFoundError, subprocess.CalledProcessError) as exc:
        print(f"::error::Swift toolchain is not available on this runner: {exc}")
        return 1

    swift_slug = parse_swift_version(ver_proc.stdout)
    lock_hash = lockfile_fingerprint(args.package_path)
    print(f"Swift toolchain: {ver_proc.stdout.strip().splitlines()[0]} (slug={swift_slug}, lockfile={lock_hash[:12]})")

    with contextlib.ExitStack() as stack:
        return run_suite(args, pkg_dir, swift_slug, lock_hash, extra_args, clock, stack)


def run_suite(args, pkg_dir, swift_slug, lock_hash, extra_args, clock, stack):
    strict_timing = str(args.strict_timing).lower() == "true"
    parallel = str(args.parallel).lower() == "true"
    persistent_cache = str(args.persistent_cache).lower() == "true"

    scratch = args.scratch_path.strip()
    if not scratch and persistent_cache and os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        repo = args.repo or os.environ.get("GITHUB_REPOSITORY", "local").split("/")[-1]
        root = args.cache_root.strip() or default_cache_root()
        scratch = str(stack.enter_context(prepare_scratch_cache(
            root, repo, args.package_path, swift_slug, lock_hash, args.cache_cap_gb
        )))
        print(f"Pure-core scratch cache: {scratch}")

    # Keep test-only options off swift build while sharing the build configuration.
    config = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    config.add_argument("-c", "--configuration")
    options, extra_args = config.parse_known_args(extra_args)
    base_flags = ["--package-path", str(pkg_dir)]
    if options.configuration:
        base_flags.extend(["-c", options.configuration])
    if scratch:
        base_flags.extend(["--scratch-path", scratch])

    build_cmd = ["swift", "build", *base_flags, "--build-tests"]
    rc, build_secs = run_timed(build_cmd, clock=clock)
    if rc != 0:
        write_outputs({
            "build-seconds": f"{build_secs:.2f}",
            "test-seconds": "",
            "invariant-seconds": "",
            "swift-version": swift_slug,
            "lockfile-hash": lock_hash,
        })
        write_summary(
            [("Build tests", build_secs, 0, f"failed (exit {rc})")],
            f"Build failed for `{args.package_path}` (exit {rc}).",
        )
        return rc

    test_cmd = ["swift", "test", *base_flags, "--skip-build"]
    if parallel:
        test_cmd.append("--parallel")
    if args.filter.strip():
        test_cmd.extend(["--filter", args.filter.strip()])
    if args.invariant_filter.strip():
        test_cmd.extend(["--skip", args.invariant_filter.strip()])
    test_cmd.extend(extra_args)

    rc, test_secs = run_timed(test_cmd, clock=clock)
    rows = [("Build tests", build_secs, 0, "ok")]
    if rc != 0:
        rows.append(("Pure-core tests", test_secs, args.max_test_seconds, f"failed (exit {rc})"))
        write_outputs({
            "build-seconds": f"{build_secs:.2f}",
            "test-seconds": f"{test_secs:.2f}",
            "invariant-seconds": "",
            "swift-version": swift_slug,
            "lockfile-hash": lock_hash,
        })
        write_summary(rows, f"Pure-core tests failed for `{args.package_path}` (exit {rc}).")
        return rc

    timing_breaches = []
    if args.max_test_seconds > 0 and test_secs > args.max_test_seconds:
        msg = f"Pure-core tests took {test_secs:.2f}s, exceeding the {args.max_test_seconds:g}s budget."
        timing_breaches.append(msg)
        rows.append(("Pure-core tests", test_secs, args.max_test_seconds, "over budget"))
    else:
        rows.append(("Pure-core tests", test_secs, args.max_test_seconds, "ok"))

    inv_secs_str = ""
    if args.invariant_filter.strip():
        inv_cmd = ["swift", "test", *base_flags, "--skip-build"]
        if parallel:
            inv_cmd.append("--parallel")
        inv_cmd.extend(["--filter", args.invariant_filter.strip()])
        inv_cmd.extend(extra_args)
        rc, inv_secs = run_timed(inv_cmd, clock=clock)
        inv_secs_str = f"{inv_secs:.2f}"
        if rc != 0:
            rows.append((f"Invariants (`{args.invariant_filter.strip()}`)", inv_secs, args.invariant_max_seconds, f"failed (exit {rc})"))
            write_outputs({
                "build-seconds": f"{build_secs:.2f}",
                "test-seconds": f"{test_secs:.2f}",
                "invariant-seconds": inv_secs_str,
                "swift-version": swift_slug,
                "lockfile-hash": lock_hash,
            })
            write_summary(rows, f"Invariant tests failed for `{args.package_path}` (exit {rc}).")
            return rc
        if args.invariant_max_seconds > 0 and inv_secs > args.invariant_max_seconds:
            msg = f"Invariant tests ({args.invariant_filter.strip()}) took {inv_secs:.2f}s, exceeding the {args.invariant_max_seconds:g}s budget."
            timing_breaches.append(msg)
            rows.append((f"Invariants (`{args.invariant_filter.strip()}`)", inv_secs, args.invariant_max_seconds, "over budget"))
        else:
            rows.append((f"Invariants (`{args.invariant_filter.strip()}`)", inv_secs, args.invariant_max_seconds, "ok"))

    write_outputs({
        "build-seconds": f"{build_secs:.2f}",
        "test-seconds": f"{test_secs:.2f}",
        "invariant-seconds": inv_secs_str,
        "swift-version": swift_slug,
        "lockfile-hash": lock_hash,
    })

    if timing_breaches:
        level = "error" if strict_timing else "warning"
        for breach in timing_breaches:
            print(f"::{level}::{breach}")
        verdict = (
            "Failed: timing budget exceeded."
            if strict_timing
            else "Passed with warnings: timing budget exceeded (strict-timing is false)."
        )
        write_summary(rows, verdict)
        return 1 if strict_timing else 0

    write_summary(rows, f"All pure-core checks passed for `{args.package_path}`.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
