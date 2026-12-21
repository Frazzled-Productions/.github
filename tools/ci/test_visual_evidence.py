"""Tests for tools/ci/visual_evidence.py.

Run: python3 -m unittest discover -s tools/ci -p 'test_*.py'
Builds real minimal PNG/JPEG/WebP binary headers and tests both `validate` and `pr-gate`
(including a local HTTP stub for head-SHA artefact lookup and sticky PR comments).
"""
import http.server
import json
import os
import pathlib
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import visual_evidence as ve  # noqa: E402


def make_png(width, height):
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">I", 13) + b"IHDR" + struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0) + b"\x00\x00\x00\x00"
    iend = struct.pack(">I", 0) + b"IEND" + b"\x00\x00\x00\x00"
    return sig + ihdr + (b"\x00" * 40) + iend


def make_jpeg(width, height):
    sof0 = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + sof0 + (b"\x00" * 64) + b"\xff\xd9"


def make_webp_vp8x(width, height):
    vp8x_payload = b"\x00\x00\x00\x00" + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    body = b"WEBP" + b"VP8X" + struct.pack("<I", len(vp8x_payload)) + vp8x_payload + (b"\x00" * 48)
    return b"RIFF" + struct.pack("<I", len(body)) + body


class ValidateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_valid_png_jpeg_webp_and_gallery_generation(self):
        (self.root / "home-light-mobile.png").write_bytes(make_png(390, 844))
        (self.root / "home-dark-desktop.jpg").write_bytes(make_jpeg(1440, 900))
        (self.root / "settings-dark-compact.webp").write_bytes(make_webp_vp8x(375, 812))

        entries, errors = ve.validate_directory(
            self.root,
            min_screenshots=3,
            require_appearances=["light", "dark"],
            require_sizes=["mobile", "desktop"],
            write_gallery=True,
        )
        self.assertEqual(errors, [])
        self.assertEqual(len(entries), 3)
        by_path = {e["path"]: e for e in entries}
        self.assertEqual((by_path["home-light-mobile.png"]["width"], by_path["home-light-mobile.png"]["height"]), (390, 844))
        self.assertEqual((by_path["home-dark-desktop.jpg"]["width"], by_path["home-dark-desktop.jpg"]["height"]), (1440, 900))
        self.assertEqual((by_path["settings-dark-compact.webp"]["width"], by_path["settings-dark-compact.webp"]["height"]), (375, 812))
        self.assertTrue((self.root / "manifest.json").is_file())
        self.assertTrue((self.root / "index.html").is_file())
        manifest = json.loads((self.root / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["appearances"], ["dark", "light"])
        self.assertIn("mobile", manifest["sizes"])
        self.assertIn("desktop", manifest["sizes"])

    def test_symlinks_and_corrupt_images_are_refused(self):
        real = self.root / "real-light-mobile.png"
        real.write_bytes(make_png(390, 844))
        (self.root / "link.png").symlink_to(real)
        (self.root / "broken.png").write_bytes(b"not a png at all" * 10)

        entries, errors = ve.validate_directory(self.root, min_screenshots=1, write_gallery=False)
        self.assertEqual(len(entries), 1)
        self.assertTrue(any("Refusing symlink" in e for e in errors), errors)
        self.assertTrue(any("Invalid screenshot `broken.png`" in e for e in errors), errors)

    def test_missing_appearance_or_size_fails_unless_warn_only(self):
        (self.root / "only-light-mobile.png").write_bytes(make_png(390, 844))
        rc_fail = ve.main([
            "validate", "--dir", str(self.root),
            "--require-appearances", "light,dark",
            "--require-sizes", "mobile,desktop",
        ])
        self.assertEqual(rc_fail, 1)

        rc_warn = ve.main([
            "validate", "--dir", str(self.root),
            "--require-appearances", "light,dark",
            "--require-sizes", "mobile,desktop",
            "--warn-only", "true",
        ])
        self.assertEqual(rc_warn, 0)


class PrGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo_dir = pathlib.Path(self.tmp.name) / "repo"
        self.repo_dir.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.repo_dir, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=self.repo_dir, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=self.repo_dir, check=True)
        (self.repo_dir / "README.md").write_text("init\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=self.repo_dir, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=self.repo_dir, check=True)
        self.base_sha = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=self.repo_dir, capture_output=True, text=True, check=True
        ).stdout.strip()

    def tearDown(self):
        self.tmp.cleanup()

    def commit_file(self, rel_path, content="x\n"):
        fp = self.repo_dir / rel_path
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=self.repo_dir, check=True)
        subprocess.run(["git", "commit", "-q", "-m", f"add {rel_path}"], cwd=self.repo_dir, check=True)
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=self.repo_dir, capture_output=True, text=True, check=True
        ).stdout.strip()

    def test_non_ui_pr_passes_without_evidence(self):
        head = self.commit_file("RoastEngine/Sources/Math.swift", "let x = 1\n")
        cwd = os.getcwd()
        try:
            os.chdir(self.repo_dir)
            rc = ve.main([
                "pr-gate", "--base-sha", self.base_sha, "--head-sha", head,
                "--pr-body", "Pure logic edit", "--post-comment", "false",
            ])
        finally:
            os.chdir(cwd)
        self.assertEqual(rc, 0)

    def test_ui_pr_fails_without_evidence_and_passes_with_body_or_no_visual_change(self):
        head = self.commit_file("RoastConductor/Views/TimerView.swift", "struct TimerView {}\n")
        cwd = os.getcwd()
        try:
            os.chdir(self.repo_dir)
            rc_missing = ve.main([
                "pr-gate", "--base-sha", self.base_sha, "--head-sha", head,
                "--pr-body", "Updated TimerView", "--post-comment", "false",
            ])
            self.assertEqual(rc_missing, 1)

            rc_img = ve.main([
                "pr-gate", "--base-sha", self.base_sha, "--head-sha", head,
                "--pr-body", "## Visual evidence\n![light](https://example.com/light.png)\n",
                "--post-comment", "false",
            ])
            self.assertEqual(rc_img, 0)

            rc_note = ve.main([
                "pr-gate", "--base-sha", self.base_sha, "--head-sha", head,
                "--pr-body", "## Visual evidence\nno-visual-change: refactor AccessibilityIdentifier only\n",
                "--post-comment", "false",
            ])
            self.assertEqual(rc_note, 0)

            rc_warn = ve.main([
                "pr-gate", "--base-sha", self.base_sha, "--head-sha", head,
                "--pr-body", "No section yet", "--warn-only", "true", "--post-comment", "false",
            ])
            self.assertEqual(rc_warn, 0)
        finally:
            os.chdir(cwd)

    def test_ui_pr_passes_when_head_sha_artifact_exists_and_updates_sticky_comment(self):
        head = self.commit_file("components/Button.tsx", "export const B = () => null;\n")
        posted = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if "/actions/artifacts" in self.path:
                    payload = {
                        "artifacts": [{
                            "id": 99,
                            "name": "visual-evidence-web",
                            "expired": False,
                            "size_in_bytes": 12345,
                            "workflow_run": {"id": 555, "head_sha": head},
                        }]
                    }
                elif "/issues/7/comments" in self.path:
                    payload = [{"id": 42, "body": f"{ve.MARKER}\nold"}]
                else:
                    payload = {}
                body = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def do_PATCH(self):
                length = int(self.headers.get("Content-Length", "0"))
                posted.append(("PATCH", self.path, json.loads(self.rfile.read(length))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        cwd = os.getcwd()
        try:
            os.chdir(self.repo_dir)
            with mock.patch.dict(os.environ, {
                "GITHUB_TOKEN": "stub-token",
                "GITHUB_API_URL": f"http://127.0.0.1:{server.server_address[1]}",
                "GITHUB_SERVER_URL": "https://github.com",
            }):
                rc = ve.main([
                    "pr-gate", "--repo", "Frazzled-Productions/demo-web",
                    "--pr-number", "7", "--base-sha", self.base_sha, "--head-sha", head,
                    "--pr-body", "No body section needed when artefact exists",
                    "--post-comment", "true",
                ])
        finally:
            os.chdir(cwd)
            server.shutdown()
            server.server_close()

        self.assertEqual(rc, 0)
        self.assertEqual(len(posted), 1)
        self.assertEqual(posted[0][0], "PATCH")
        self.assertIn("visual-evidence-web", posted[0][2]["body"])
        self.assertIn("ready for visual review", posted[0][2]["body"])



class ReviewRegressionTests(unittest.TestCase):
    def test_hidden_directory(self):
        self.assertTrue(ve.path_matches_globs("./.storybook/x.css", [".storybook/*"]))

    def test_paginate_past_stale_head(self):
        def artifact(sha):
            return {"name": "visual-evidence", "workflow_run": {"head_sha": sha}}

        pages = [{"artifacts": [artifact("old")] * 100}, {"artifacts": [artifact("new")]}]
        with mock.patch.object(ve, "github_api", side_effect=pages) as api:
            found = ve.find_head_artifacts("org/repo", "new", "visual", "token")
            self.assertEqual(len(found), 1)
            self.assertIn("&page=2", api.call_args.args[1])

    def test_upload_requires_valid_even_in_warning_mode(self):
        root = pathlib.Path(__file__).resolve().parents[2]
        for path, step in [("actions/visual-evidence/action.yml", "validate"),
                           (".github/workflows/visual-evidence.yml", "check")]:
            source = (root / path).read_text()
            condition = source.split("uses: actions/upload-artifact")[0].rstrip().splitlines()[-1]
            self.assertIn(f"success() && steps.{step}.outputs.valid == 'true'", condition)
            self.assertNotIn("\n  pull-requests: write", source)
            self.assertNotIn("\n      pull-requests: write", source)


if __name__ == "__main__":
    unittest.main()
