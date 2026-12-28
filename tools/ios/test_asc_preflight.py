import json
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import asc_preflight as gate


def png(colour):
    def chunk(tag, data):
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data))
        )

    header = struct.pack(">IIBBBBB", 1024, 1024, 8, colour, 0, 0, 0)
    rows = bytes(1024 * (1 + 1024 * {2: 3, 4: 2, 6: 4}[colour]))
    return (
        gate.PNG
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


class Bundle(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.icon = self.root / "AppIcon.appiconset" / "icon.png"
        self.icon.parent.mkdir()
        self.manifest = self.root / "PrivacyInfo.xcprivacy"
        self.manifest.touch()

    def rules(self):
        return [k for k, _ in gate.bundle(self.root)]

    def test_icons(self):
        rgb = png(2)
        self.icon.write_bytes(rgb)
        self.assertEqual(self.rules(), [])
        for bad in [
            png(4),
            png(6),
            b"\xff\xd8\xff\xe0\x00\x10JFIF\x00",
            rgb[:33],
            rgb[:-1],
            rgb[:45] + b"oops" + rgb[49:],
        ]:
            self.icon.write_bytes(bad)
            self.assertEqual(self.rules(), [gate.ICON])

    def test_missing_asset(self):
        self.icon.with_name("Contents.json").write_text(
            json.dumps({"images": [{"filename": "missing.png", "size": "1024x1024"}]})
        )
        self.assertEqual(self.rules(), [gate.ICON])

    def test_json_status(self):
        for expected in [0, 1]:
            result = subprocess.run(
                [sys.executable, gate.__file__, "--repo-root", self.root, "--json"],
                check=False,
                capture_output=True,
            )
            self.assertEqual(result.returncode, expected)
            report = json.loads(result.stdout)
            self.assertEqual(report["passed"], not expected)
            if expected:
                self.assertEqual(report["findings"][0]["rule"], gate.MANIFEST)
            else:
                self.manifest.unlink()

    def test_swift(self):
        args = 'if ProcessInfo.processInfo\n.arguments.contains("-UITest") {}'
        for code, count in [
            (args, 1),
            ("// " + args, 0),
            (f"#if DEBUG\n#if os(iOS)\n{args}\n#endif\n#endif", 0),
            (f"#if DEBUG\n#else\n{args}\n#endif", 1),
            (f"#if !DEBUG\n{args}\n#endif", 1),
            (f"#if DEBUG || RELEASE\n{args}\n#endif", 1),
        ]:
            (self.root / "App.swift").write_text(code)
            self.assertEqual(self.rules(), [gate.DEBUG] * count)


class Live(unittest.TestCase):
    def setUp(self):
        self.locales = [
            {
                "attributes": {
                    "locale": lang,
                    "description": "Terms of Use: https://example.org/legal\nPrivacy: https://example.org/p",
                }
            }
            for lang in ("en-US", "en-CA", "en-GB")
        ]
        self.subs = []
        self.iaps = []
        self.pages = {
            "v1/apps/1/subscriptionGroups": [{"id": "g"}],
            "v1/subscriptionGroups/g/subscriptions": self.subs,
            "v1/apps/1/inAppPurchasesV2": self.iaps,
            "v1/apps/1/appInfos": [],
            "v1/apps/1/appStoreVersions": [{"id": "v"}],
            "v1/appStoreVersions/v/appStoreVersionLocalizations": self.locales,
        }
        self.subs.append({"id": "s", "attributes": {"state": "APPROVED"}})

    def check(self, offline=True):
        return list(gate.live("1", lambda p: self.pages[p.split("?")[0]], offline))

    def test_one_missing(self):
        self.assertEqual(self.check(), [])
        self.locales[1]["attributes"]["description"] = "Privacy: https://example.org/p"
        self.assertEqual(
            self.check(), [(gate.EULA, "v en-CA: add a labelled HTTPS terms link")]
        )
        self.subs.clear()
        self.assertEqual(self.check(), [])

    def test_privacy(self):
        self.locales[0]["attributes"]["description"] = (
            "https://www.apple.com/legal/internet-services/itunes/dev/stdeula/"
        )
        self.assertIn("privacy", self.check()[0][1])
        self.pages["v1/apps/1/appInfos"] = [{"id": "a"}]
        self.pages["v1/appInfos/a/appInfoLocalizations"] = [
            {
                "attributes": {
                    "locale": "en-US",
                    "privacyPolicyUrl": "https://example.org/privacy",
                }
            }
        ]
        self.assertEqual(self.check(), [])

    def test_products(self):
        for items, key in [
            (self.subs, "subscriptionLocalizations"),
            (self.iaps, "inAppPurchaseLocalizations"),
        ]:
            for state in ["MISSING_METADATA", "READY_TO_SUBMIT", "WAITING_FOR_REVIEW"]:
                rel = {}
                items.append(
                    {
                        "id": "product",
                        "attributes": {"state": state},
                        "relationships": rel,
                    }
                )
                self.assertEqual(self.check()[0][0], gate.SHOT)
                rel[key] = {"data": [{"id": "loc"}]}
                self.assertEqual(self.check()[0][0], gate.SHOT)
                rel["appStoreReviewScreenshot"] = {"data": {"id": "shot"}}
                self.assertEqual(self.check(), [])

    @patch("asc_preflight.build_opener")
    def test_network(self, opener):
        fetch = opener.return_value.open
        fetch.return_value.__enter__.return_value.status = 200
        self.assertEqual(self.check(False), [])
        self.assertEqual(fetch.call_count, 2)
        for status in [404, 302]:
            fetch.side_effect = HTTPError("url", status, "failed", {}, None)
            self.assertEqual(len(self.check(False)), 6)
        self.assertFalse(gate.reachable("http://example.org", True))

    @patch("asc_preflight.build_opener")
    def test_pagination(self, opener):
        import io

        fetch = opener.return_value.open
        fetch.side_effect = [
            io.BytesIO(json.dumps({"data": [i], "links": {"next": url}}).encode())
            for i, url in enumerate([gate.API + "next", None])
        ]
        self.assertEqual(list(gate.resources("first", "jwt")), [0, 1])
