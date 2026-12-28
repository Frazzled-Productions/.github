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


def png(colour, size=1024):
    def chunk(tag, data):
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data))
        )

    header = struct.pack(">IIBBBBB", size, size, 8, colour, 0, 0, 0)
    rows = bytes(size * (1 + size * {2: 3, 4: 2, 6: 4}[colour]))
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

    def test_small_icons(self):
        rgb = png(2, 180)
        self.icon.write_bytes(rgb)
        self.assertEqual(self.rules(), [])
        self.assertFalse(gate.check_icon(self.icon, True))
        for bad in (png(6, 180), rgb[:33], rgb[:-1], png(2, 0)):
            self.icon.write_bytes(bad)
            self.assertEqual(self.rules(), [gate.ICON])

    def test_lexer(self):
        read = "ProcessInfo.processInfo.arguments"
        for code, count in [
            (f'let help = "{read}"', 0),
            (f'let raw = #"a " {read}"#', 0),
            (f'let s = "/*"\n{read}\nlet e = "*/"', 1),
            (f'let doc = """\n#if DEBUG\n"""\n{read}', 1),
            (f"// glob /*\n{read}\n// */", 1),
            (f"/* outer /* inner */\n{read}\n*/", 0),
            (f"#if (DEBUG)\n{read}\n#endif", 0),
            (f"#if DEBUG && (os(iOS) || os(macOS))\n{read}\n#endif", 0),
            (f"#if (DEBUG && os(iOS)) || os(macOS)\n{read}\n#endif", 1),
        ]:
            (self.root / "App.swift").write_text(code)
            self.assertEqual(self.rules(), [gate.DEBUG] * count, code)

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

    def test_active_metadata(self):
        old = {
            "id": "old",
            "attributes": {"appStoreState": "READY_FOR_SALE", "versionString": "1.0"},
        }
        current = {
            "id": "v",
            "attributes": {
                "appVersionState": "PREPARE_FOR_SUBMISSION",
                "versionString": "1.1",
            },
        }
        versions = [
            old,
            current,
            {
                "id": "gone",
                "attributes": {"appStoreState": "REPLACED_WITH_NEW_VERSION"},
            },
        ]
        self.pages["v1/apps/1/appStoreVersions"] = versions
        self.pages["v1/apps/1/appInfos"] = [
            old,
            {"id": "active", "attributes": {"state": "PREPARE_FOR_SUBMISSION"}},
        ]
        self.pages["v1/appInfos/active/appInfoLocalizations"] = []
        self.assertEqual(self.check(), [])
        self.locales[0]["attributes"]["description"] = "EULA: https://example.org/legal"
        self.pages["v1/apps/1/appInfos"][1]["attributes"]["state"] = "PENDING_RELEASE"
        self.assertIn("privacy", self.check()[0][1])
        self.assertEqual(gate.select_versions(versions, "old"), [old])
        current["attributes"]["appVersionState"] = "READY_FOR_DISTRIBUTION"
        self.assertEqual(gate.select_versions(versions, None), [current])
        with self.assertRaises(ValueError):
            list(gate.live("../bad", None))

    @patch("asc_preflight.socket.getaddrinfo")
    def test_private_addresses(self, dns):
        for host in [
            "localhost",
            "127.0.0.1",
            "[::1]",
            "[::ffff:10.0.0.1]",
            "169.254.169.254",
            "192.168.1.1",
            "168.63.129.16",
        ]:
            self.assertFalse(gate.reachable("https://" + host + "/", False))
        dns.return_value = [(2, 1, 6, "", (ip, 443)) for ip in ("1.1.1.1", "10.0.0.1")]
        self.assertFalse(gate.reachable("https://example.org/", False))
        with self.assertRaises(ValueError):
            gate.HTTPSOnly().redirect_request(
                gate.Request("https://example.com"),
                None,
                302,
                "",
                {},
                "https://example.org/",
            )

    @patch(
        "asc_preflight.socket.getaddrinfo",
        return_value=[(2, 1, 6, "", ("1.1.1.1", 443))],
    )
    @patch("asc_preflight.build_opener")
    def test_fallback(self, opener, dns):
        fetch = opener.return_value.open
        response = fetch.return_value
        response.__enter__.return_value.status = 200
        for status in (403, 405, 501):
            fetch.reset_mock()
            fetch.side_effect = [HTTPError("url", status, "failed", {}, None), response]
            self.assertTrue(gate.reachable("https://example.org", False))
            requests = [call.args[0] for call in fetch.call_args_list]
            self.assertEqual([req.get_method() for req in requests], ["HEAD", "GET"])
            self.assertTrue(all(req.get_header("User-agent") for req in requests))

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
    @patch(
        "asc_preflight.socket.getaddrinfo",
        return_value=[(2, 1, 6, "", ("1.1.1.1", 443))],
    )
    def test_network(self, dns, opener):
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
