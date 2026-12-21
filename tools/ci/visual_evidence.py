#!/usr/bin/env python3
"""Visual UI evidence validator and PR gate (100x SDLC CI improvements).

Pure Python stdlib (no Pillow or third-party dependencies). Two subcommands:

  validate   Verify a folder of Simulator or browser screenshots (no symlinks, valid PNG/JPEG/WebP
             headers and non-trivial bytes, inferred light/dark appearance and viewport/size tags,
             optional coverage minimums), write manifest.json and an inspectable index.html gallery,
             append a table to $GITHUB_STEP_SUMMARY and optionally update a sticky PR comment.

  pr-gate    Check whether a PR touches UI paths (configurable globs or sensible iOS + web defaults,
             plus an opt-in PR label). Non-UI PRs pass immediately. UI PRs pass when they have a
             validated local evidence folder, a visual-evidence workflow artefact on the PR's head
             SHA, or a "## Visual evidence" section in the PR body containing screenshot links or an
             explicit "no-visual-change:" note.

Tests: tools/ci/test_visual_evidence.py.
"""
import argparse
import fnmatch
import hashlib
import html
import json
import os
import pathlib
import re
import struct
import subprocess
import sys
import urllib.error
import urllib.request

MARKER = "<!-- visual-evidence -->"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
MIN_IMAGE_BYTES = 64

APPEARANCE_TOKENS = {
    "light": "light",
    "lightmode": "light",
    "day": "light",
    "dark": "dark",
    "darkmode": "dark",
    "night": "dark",
}

SIZE_TOKENS = {
    "compact": "compact",
    "regular": "regular",
    "mobile": "mobile",
    "desktop": "desktop",
    "tablet": "tablet",
    "iphone": "iphone",
    "ipad": "ipad",
    "watch": "watch",
    "small": "small",
    "medium": "medium",
    "large": "large",
    "se": "se",
    "pro": "pro",
    "promax": "promax",
    "max": "max",
    "375": "mobile",
    "390": "mobile",
    "430": "mobile",
    "768": "tablet",
    "1280": "desktop",
    "1440": "desktop",
}

DEFAULT_UI_PATHS = [
    # iOS SwiftUI / UIKit / Assets
    "**/Views/**",
    "**/View/**",
    "**/Screens/**",
    "**/Components/**",
    "**/UI/**",
    "**/Assets.xcassets/**",
    "**/*View.swift",
    "**/*Screen.swift",
    "**/*Sheet.swift",
    "**/*Style.swift",
    "**/*Theme.swift",
    # Web Next.js / React / CSS
    "app/**/*.tsx",
    "app/**/*.css",
    "src/app/**/*.tsx",
    "src/components/**",
    "components/**",
    "styles/**",
    "**/*.css",
    "**/*.scss",
]


def parse_png_dimensions(data):
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    w, h = struct.unpack(">II", data[16:24])
    return (w, h) if w > 0 and h > 0 else None


def parse_jpeg_dimensions(data):
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    i = 2
    n = len(data)
    sof_markers = {
        0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
        0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
    }
    while i < n:
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            break
        marker = data[i]
        i += 1
        if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        if i + 2 > n:
            break
        seg_len = struct.unpack(">H", data[i:i + 2])[0]
        if seg_len < 2 or i + seg_len > n:
            break
        if marker in sof_markers:
            if seg_len < 7:
                return None
            h, w = struct.unpack(">HH", data[i + 3:i + 7])
            return (w, h) if w > 0 and h > 0 else None
        i += seg_len
    return None


def parse_webp_dimensions(data):
    if len(data) < 30 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    chunk = data[12:16]
    if chunk == b"VP8X":
        w = 1 + int.from_bytes(data[24:27], "little")
        h = 1 + int.from_bytes(data[27:30], "little")
        return (w, h) if w > 0 and h > 0 else None
    if chunk == b"VP8 ":
        if data[23:26] != b"\x9d\x01\x2a":
            return None
        w = struct.unpack("<H", data[26:28])[0] & 0x3FFF
        h = struct.unpack("<H", data[28:30])[0] & 0x3FFF
        return (w, h) if w > 0 and h > 0 else None
    if chunk == b"VP8L":
        if len(data) < 25 or data[20] != 0x2F:
            return None
        b0, b1, b2, b3 = data[21:25]
        w = 1 + (((b1 & 0x3F) << 8) | b0)
        h = 1 + (((b3 & 0x0F) << 10) | (b2 << 2) | ((b1 & 0xC0) >> 6))
        return (w, h) if w > 0 and h > 0 else None
    return None


def inspect_image(path):
    """Return (fmt, width, height, size_bytes, sha256) or raise ValueError."""
    data = pathlib.Path(path).read_bytes()
    size = len(data)
    if size < MIN_IMAGE_BYTES:
        raise ValueError(f"file is too small ({size} bytes; minimum {MIN_IMAGE_BYTES})")
    ext = pathlib.Path(path).suffix.lower()
    if ext == ".png":
        dims = parse_png_dimensions(data)
        fmt = "png"
    elif ext in (".jpg", ".jpeg"):
        dims = parse_jpeg_dimensions(data)
        fmt = "jpeg"
    elif ext == ".webp":
        dims = parse_webp_dimensions(data)
        fmt = "webp"
    else:
        raise ValueError(f"unsupported image extension {ext!r}")
    if dims is None:
        raise ValueError(f"invalid or corrupt {fmt.upper()} header")
    return fmt, dims[0], dims[1], size, hashlib.sha256(data).hexdigest()


def infer_tags(rel_path):
    """Infer appearance (light/dark) and size/viewport tags from a relative path."""
    tokens = [t.lower() for t in re.split(r"[/\\._\-\s]+", rel_path) if t]
    appearances = sorted({APPEARANCE_TOKENS[t] for t in tokens if t in APPEARANCE_TOKENS})
    sizes = sorted({SIZE_TOKENS[t] for t in tokens if t in SIZE_TOKENS})
    return appearances, sizes


def parse_csv(raw):
    return [item.strip().lower() for item in (raw or "").split(",") if item.strip()]


def validate_directory(
    directory,
    min_screenshots=1,
    require_appearances=(),
    require_sizes=(),
    write_gallery=True,
):
    """Validate screenshot files in `directory`. Return (entries, errors)."""
    root = pathlib.Path(directory)
    errors = []
    entries = []
    if not root.is_dir():
        return entries, [f"Evidence directory does not exist: {directory}"]

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        filenames.sort()
        for dname in list(dirnames):
            full_d = pathlib.Path(dirpath) / dname
            if full_d.is_symlink():
                errors.append(f"Refusing symlink directory in evidence folder: {full_d.relative_to(root)}")
                dirnames.remove(dname)
        for fname in filenames:
            full = pathlib.Path(dirpath) / fname
            rel = full.relative_to(root).as_posix()
            if full.is_symlink():
                errors.append(f"Refusing symlink in evidence folder: {rel}")
                continue
            if full.suffix.lower() not in IMAGE_EXTS:
                continue
            try:
                fmt, w, h, size, sha = inspect_image(full)
            except ValueError as exc:
                errors.append(f"Invalid screenshot `{rel}`: {exc}")
                continue
            appearances, sizes = infer_tags(rel)
            entries.append({
                "path": rel,
                "format": fmt,
                "width": w,
                "height": h,
                "bytes": size,
                "sha256": sha,
                "appearances": appearances,
                "sizes": sizes,
            })

    if len(entries) < min_screenshots:
        errors.append(
            f"Found {len(entries)} valid screenshot(s) in `{directory}`, "
            f"fewer than the required minimum of {min_screenshots}."
        )

    seen_appearances = {a for e in entries for a in e["appearances"]}
    for req in require_appearances:
        if req not in seen_appearances:
            errors.append(
                f"Missing required appearance coverage `{req}` "
                f"(detected: {', '.join(sorted(seen_appearances)) or 'none'})."
            )

    seen_sizes = {s for e in entries for s in e["sizes"]}
    for req in require_sizes:
        if req not in seen_sizes:
            errors.append(
                f"Missing required screen-size/viewport coverage `{req}` "
                f"(detected: {', '.join(sorted(seen_sizes)) or 'none'})."
            )

    if write_gallery and entries:
        manifest = {
            "count": len(entries),
            "appearances": sorted(seen_appearances),
            "sizes": sorted(seen_sizes),
            "screenshots": entries,
        }
        (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        cards = []
        for e in entries:
            esc_path = html.escape(e["path"], quote=True)
            tags = ", ".join(e["appearances"] + e["sizes"]) or "untagged"
            cards.append(
                "<figure class='card'>"
                f"<img src='{esc_path}' alt='{esc_path}' loading='lazy'>"
                f"<figcaption><strong>{esc_path}</strong><br>"
                f"{e['width']}x{e['height']} {e['format'].upper()} ({e['bytes']} B) | {html.escape(tags)}</figcaption>"
                "</figure>"
            )
        gallery_html = (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<title>Visual UI Evidence</title>"
            "<style>"
            "body{font-family:system-ui,-apple-system,sans-serif;margin:24px;background:#f5f5f7;color:#111}"
            "body.dark{background:#121214;color:#f2f2f7}"
            ".grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:16px}"
            ".card{background:#fff;border-radius:10px;padding:12px;margin:0;box-shadow:0 1px 4px rgba(0,0,0,.1)}"
            "body.dark .card{background:#1e1e22}"
            ".card img{width:100%;height:auto;border-radius:6px;display:block}"
            "figcaption{margin-top:8px;font-size:12px;line-height:1.4;word-break:break-word}"
            "button{margin-bottom:16px;padding:6px 12px;border-radius:6px;border:1px solid #888;cursor:pointer}"
            "</style></head><body>"
            "<h1>Visual UI Evidence</h1>"
            "<button type='button' onclick=\"document.body.classList.toggle('dark')\">Toggle backdrop</button>"
            f"<div class='grid'>{''.join(cards)}</div>"
            "</body></html>\n"
        )
        (root / "index.html").write_text(gallery_html, encoding="utf-8")

    return entries, errors


def render_validate_markdown(entries, errors, artifact_name="", run_url="", warn_only=False):
    lines = [MARKER, "### Visual UI evidence", ""]
    if artifact_name:
        if run_url:
            lines.append(f"Artefact: `{artifact_name}` ([open workflow run]({run_url}))")
        else:
            lines.append(f"Artefact: `{artifact_name}`")
        lines.append("")
    if entries:
        lines.extend([
            "| Screenshot | Appearance | Size / viewport | Dimensions | Bytes | SHA-256 |",
            "|---|---|---|---|---:|---|",
        ])
        for e in entries:
            app = ", ".join(e["appearances"]) or "unspecified"
            sz = ", ".join(e["sizes"]) or "unspecified"
            lines.append(
                f"| `{e['path']}` | {app} | {sz} | {e['width']}x{e['height']} | {e['bytes']} | `{e['sha256'][:10]}` |"
            )
        lines.append("")
    if errors:
        lines.append("**Findings:**")
        for err in errors:
            lines.append(f"- {err}")
        if warn_only:
            lines.append("")
            lines.append("_Warn-only mode: this check reports findings without failing the PR._")
    else:
        lines.append(f"Validated {len(entries)} screenshot(s) ready for visual inspection.")
    return "\n".join(lines) + "\n"


def path_matches_globs(path, globs):
    """Match a repo-relative path against simple glob patterns including '**/'."""
    norm = path[2:] if path.startswith("./") else path
    for pattern in globs:
        p = pattern.strip()
        if not p:
            continue
        if fnmatch.fnmatch(norm, p):
            return True
        if p.startswith("**/") and fnmatch.fnmatch(norm, p[3:]):
            return True
        if "/**/" in p:
            head, tail = p.split("/**/", 1)
            if fnmatch.fnmatch(norm, f"{head}/{tail}"):
                return True
    return False


def match_ui_files(files, patterns):
    globs = [p.strip() for p in patterns if p.strip()] or DEFAULT_UI_PATHS
    return sorted({f for f in files if path_matches_globs(f, globs)})


def extract_visual_evidence_section(body):
    m = re.search(r"^##\s*Visual evidence\s*$(.*?)(?=^##\s|\Z)", body or "", re.M | re.S | re.I)
    if not m:
        return ""
    return re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S).strip()


def has_pr_body_evidence(body):
    """True when the PR body has a ## Visual evidence section with an image/artefact link or explicit note."""
    section = extract_visual_evidence_section(body)
    if not section:
        return False, "missing `## Visual evidence` section in the PR body"
    if re.search(r"!\[[^\]]*\]\([^)]+\)", section):
        return True, "PR body includes screenshot markdown in `## Visual evidence`"
    if re.search(r"<img\b[^>]*\bsrc=", section, re.I):
        return True, "PR body includes an `<img>` screenshot in `## Visual evidence`"
    if re.search(r"https?://github\.com/[^\s)]+/(?:user-attachments/assets|actions/runs)/", section):
        return True, "PR body links visual evidence in `## Visual evidence`"
    if re.search(r"\bno-visual-change\s*:\s*\S+", section, re.I):
        return True, "PR body documents `no-visual-change:` in `## Visual evidence`"
    return False, (
        "`## Visual evidence` is present but has no screenshot image, artefact link or "
        "`no-visual-change: <reason>` explanation"
    )


def github_api(method, url, token, payload=None):
    req = urllib.request.Request(
        url,
        method=method,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "frazzled-visual-evidence",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read()
        return json.loads(raw) if raw else None


def find_head_artifacts(repo, head_sha, prefix, token, api_url="https://api.github.com"):
    """Return non-expired artefacts matching `prefix` created for `head_sha`."""
    if not token or not repo or not head_sha:
        return []
    found = []
    page = 1
    while True:
        url = f"{api_url}/repos/{repo}/actions/artifacts?per_page=100&page={page}"
        try:
            data = github_api("GET", url, token) or {}
        except Exception as exc:
            print(f"::warning::Could not query workflow artefacts: {exc}")
            break
        batch = data.get("artifacts", [])
        for art in batch:
            if art.get("expired"):
                continue
            name = art.get("name") or ""
            wrun = art.get("workflow_run") or {}
            if wrun.get("head_sha") == head_sha and name.startswith(prefix):
                found.append({
                    "id": art.get("id"),
                    "name": name,
                    "size_in_bytes": art.get("size_in_bytes", 0),
                    "run_id": wrun.get("id"),
                })
        if found or len(batch) < 100:
            break
        page += 1
    return found


def upsert_pr_comment(repo, pr_number, body, token, api_url="https://api.github.com", create_if_missing=True):
    if not token or not repo or not pr_number:
        return
    try:
        existing = None
        page = 1
        while existing is None:
            batch = github_api(
                "GET",
                f"{api_url}/repos/{repo}/issues/{pr_number}/comments?per_page=100&page={page}",
                token,
            ) or []
            existing = next((c for c in batch if MARKER in (c.get("body") or "")), None)
            if len(batch) < 100:
                break
            page += 1
        if existing:
            github_api("PATCH", f"{api_url}/repos/{repo}/issues/comments/{existing['id']}", token, {"body": body})
        elif create_if_missing:
            github_api("POST", f"{api_url}/repos/{repo}/issues/{pr_number}/comments", token, {"body": body})
    except Exception as exc:
        print(f"::warning::Could not update the sticky PR comment: {exc}")


def write_step_summary(markdown_text):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(markdown_text.replace(MARKER, "").lstrip())


def write_github_outputs(values):
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            for k, v in values.items():
                fh.write(f"{k}={v}\n")


def cmd_validate(args):
    warn_only = str(args.warn_only).lower() == "true"
    write_gallery = str(args.write_gallery).lower() == "true"
    req_app = parse_csv(args.require_appearances)
    req_sizes = parse_csv(args.require_sizes)

    entries, errors = validate_directory(
        args.dir,
        min_screenshots=args.min_screenshots,
        require_appearances=req_app,
        require_sizes=req_sizes,
        write_gallery=write_gallery,
    )

    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    repo = args.repo or os.environ.get("GITHUB_REPOSITORY", "")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    run_url = f"{server}/{repo}/actions/runs/{run_id}" if (repo and run_id) else ""

    comment = render_validate_markdown(
        entries,
        errors,
        artifact_name=args.artifact_name,
        run_url=run_url,
        warn_only=warn_only,
    )
    write_step_summary(comment)
    write_github_outputs({
        "screenshot-count": str(len(entries)),
        "appearances": ",".join(sorted({a for e in entries for a in e["appearances"]})),
        "sizes": ",".join(sorted({s for e in entries for s in e["sizes"]})),
        "valid": "false" if errors else "true",
    })

    if str(args.post_comment).lower() == "true" and args.pr_number:
        upsert_pr_comment(
            repo,
            int(args.pr_number),
            comment,
            os.environ.get("GITHUB_TOKEN", ""),
            api_url=os.environ.get("GITHUB_API_URL", "https://api.github.com"),
            create_if_missing=True,
        )

    for err in errors:
        level = "warning" if warn_only else "error"
        print(f"::{level}::{err}")
    if not errors:
        print(f"Visual evidence valid: {len(entries)} screenshot(s) in {args.dir}.")
        return 0
    return 0 if warn_only else 1


def git_changed_files(base, head):
    mb = subprocess.run(["git", "merge-base", base, head], capture_output=True, text=True, check=True).stdout.strip()
    diff = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", mb, head],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [line for line in diff.splitlines() if line]


def cmd_pr_gate(args):
    warn_only = str(args.warn_only).lower() == "true"
    force = str(args.force).lower() == "true"
    repo = args.repo or os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("GITHUB_TOKEN", "")
    api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")

    event_path = os.environ.get("GITHUB_EVENT_PATH", "")
    event = {}
    if event_path and os.path.isfile(event_path):
        event = json.loads(pathlib.Path(event_path).read_text(encoding="utf-8"))
    pr = event.get("pull_request")

    pr_number = int(args.pr_number) if args.pr_number else (pr.get("number") if pr else None)
    pr_body = args.pr_body if args.pr_body is not None else ((pr or {}).get("body") or "")
    base_sha = args.base_sha or ((pr or {}).get("base", {}).get("sha") or "")
    head_sha = args.head_sha or ((pr or {}).get("head", {}).get("sha") or os.environ.get("GITHUB_SHA", ""))
    labels = {lbl.get("name", "") for lbl in (pr or {}).get("labels", []) if isinstance(lbl, dict)}

    patterns = [p.strip() for p in (args.ui_paths or "").splitlines() if p.strip()]
    ui_files = []
    if force or (args.opt_in_label and args.opt_in_label in labels):
        ui_needed = True
        trigger_reason = "forced or opt-in label present"
    elif base_sha and head_sha:
        try:
            changed = git_changed_files(base_sha, head_sha)
            ui_files = match_ui_files(changed, patterns)
            ui_needed = bool(ui_files)
            trigger_reason = f"{len(ui_files)} UI file(s) changed" if ui_needed else "no UI files changed"
        except subprocess.CalledProcessError as exc:
            ui_needed = True
            trigger_reason = f"git diff failed ({exc}); failing safe"
    else:
        ui_needed = bool(args.evidence_dir)
        trigger_reason = "non-PR run with evidence-dir" if ui_needed else "non-PR run with no UI diff"

    write_github_outputs({"ui-changed": "true" if ui_needed else "false"})

    if not ui_needed:
        msg = f"{MARKER}\n### Visual UI evidence\n\nNo UI files changed ({trigger_reason}); visual evidence not required.\n"
        write_step_summary(msg)
        if str(args.post_comment).lower() == "true" and pr_number:
            upsert_pr_comment(repo, pr_number, msg, token, api_url=api_url, create_if_missing=False)
        print(f"Visual evidence gate: skipped ({trigger_reason}).")
        return 0

    if args.evidence_dir and pathlib.Path(args.evidence_dir).is_dir():
        sub = argparse.Namespace(
            dir=args.evidence_dir,
            min_screenshots=args.min_screenshots,
            require_appearances=args.require_appearances,
            require_sizes=args.require_sizes,
            write_gallery="true",
            artifact_name=args.artifact_prefix,
            warn_only=str(warn_only).lower(),
            post_comment=args.post_comment,
            pr_number=str(pr_number or ""),
            repo=repo,
        )
        return cmd_validate(sub)

    artifacts = find_head_artifacts(repo, head_sha, args.artifact_prefix, token, api_url=api_url)
    body_ok, body_reason = has_pr_body_evidence(pr_body)

    lines = [MARKER, "### Visual UI evidence", ""]
    if ui_files:
        preview = ", ".join(f"`{f}`" for f in ui_files[:8])
        more = f" (+{len(ui_files) - 8} more)" if len(ui_files) > 8 else ""
        lines.append(f"UI files touched: {preview}{more}.")
        lines.append("")

    if artifacts:
        lines.append("Uploaded screenshot artefacts for this commit:")
        for art in artifacts:
            run_link = f"{server}/{repo}/actions/runs/{art['run_id']}" if art.get("run_id") else ""
            link_md = f" ([run]({run_link}))" if run_link else ""
            lines.append(f"- `{art['name']}` ({art['size_in_bytes']} B){link_md}")
        lines.append("")

    if artifacts or body_ok:
        verdict_detail = (
            f"Found {len(artifacts)} visual artefact(s) on head `{head_sha[:7]}`."
            if artifacts
            else f"{body_reason}."
        )
        lines.append(f"Status: **ready for visual review** ({verdict_detail})")
        comment = "\n".join(lines) + "\n"
        write_step_summary(comment)
        if str(args.post_comment).lower() == "true" and pr_number:
            upsert_pr_comment(repo, pr_number, comment, token, api_url=api_url, create_if_missing=False)
        print(f"Visual evidence gate passed: {verdict_detail}")
        return 0

    lines.extend([
        f"**Missing visual proof for UI changes:** no `{args.artifact_prefix}*` artefact found on head "
        f"`{head_sha[:7] or 'unknown'}` and {body_reason}.",
        "",
        "To satisfy this check, either:",
        f"1. Upload Simulator or browser screenshots via `Frazzled-Productions/.github/actions/visual-evidence@v1` (artefact prefix `{args.artifact_prefix}`), or",
        "2. Add a `## Visual evidence` section to the PR body with light/dark/screen-size screenshots or a `no-visual-change: <reason>` note.",
    ])
    if warn_only:
        lines.append("")
        lines.append("_Warn-only mode: this check reports findings without failing the PR._")
    comment = "\n".join(lines) + "\n"
    write_step_summary(comment)
    if str(args.post_comment).lower() == "true" and pr_number:
        upsert_pr_comment(repo, pr_number, comment, token, api_url=api_url, create_if_missing=True)

    level = "warning" if warn_only else "error"
    print(f"::{level}::UI PR lacks visual screenshot artefact (`{args.artifact_prefix}*`) and PR body proof ({body_reason}).")
    return 0 if warn_only else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="Visual UI evidence helper.")
    sub = ap.add_subparsers(dest="command", required=True)

    v = sub.add_parser("validate")
    v.add_argument("--dir", required=True)
    v.add_argument("--min-screenshots", type=int, default=1)
    v.add_argument("--require-appearances", default="")
    v.add_argument("--require-sizes", default="")
    v.add_argument("--write-gallery", default="true")
    v.add_argument("--artifact-name", default="visual-evidence")
    v.add_argument("--warn-only", default="false")
    v.add_argument("--post-comment", default="false")
    v.add_argument("--pr-number", default="")
    v.add_argument("--repo", default="")

    g = sub.add_parser("pr-gate")
    g.add_argument("--ui-paths", default="")
    g.add_argument("--opt-in-label", default="visual-evidence")
    g.add_argument("--evidence-dir", default="")
    g.add_argument("--artifact-prefix", default="visual-evidence")
    g.add_argument("--min-screenshots", type=int, default=1)
    g.add_argument("--require-appearances", default="")
    g.add_argument("--require-sizes", default="")
    g.add_argument("--warn-only", default="false")
    g.add_argument("--force", default="false")
    g.add_argument("--post-comment", default="true")
    g.add_argument("--pr-number", default="")
    g.add_argument("--pr-body", default=None)
    g.add_argument("--base-sha", default="")
    g.add_argument("--head-sha", default="")
    g.add_argument("--repo", default="")

    args = ap.parse_args(argv)
    if args.command == "validate":
        return cmd_validate(args)
    return cmd_pr_gate(args)


if __name__ == "__main__":
    sys.exit(main())
