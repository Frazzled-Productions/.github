"""App Store submission checks. See docs/app-review-lessons.md."""

import argparse
import base64
import ipaddress
import json
import os
import re
import socket
import struct
import subprocess
import tempfile
import time
import zlib
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import (
    HTTPRedirectHandler,
    HTTPSHandler,
    ProxyHandler,
    Request,
    build_opener,
)

API = "https://api.appstoreconnect.apple.com/"
EULA = "ASC-3.1.2-EULA"
SHOT = "ASC-IAP-SCREENSHOT"
ICON = "BUNDLE-APPICON-PNG"
DEBUG = "BUNDLE-DEBUG-LAUNCH-ARGS"
MANIFEST = "BUNDLE-PRIVACY-MANIFEST"
PNG = b"\x89PNG\r\n\x1a\n"


def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def token():
    now = int(time.time())
    parts = [
        {"alg": "ES256", "kid": os.environ["ASC_KEY_ID"], "typ": "JWT"},
        {
            "iss": os.environ["ASC_ISSUER_ID"],
            "iat": now,
            "exp": now + 900,
            "aud": "appstoreconnect-v1",
        },
    ]
    payload = ".".join(encode(json.dumps(p).encode()) for p in parts)
    with tempfile.NamedTemporaryFile() as key:
        key.write(os.environ["ASC_PRIVATE_KEY"].encode())
        key.flush()
        der = subprocess.check_output(
            ["openssl", "dgst", "-sha256", "-sign", key.name],
            input=payload.encode(),
            stderr=subprocess.PIPE,
        )
    # OpenSSL emits two DER integers. JOSE expects fixed-width R || S.
    raw = b""
    pos = 2
    for _ in range(2):
        size = der[pos + 1]
        raw += int.from_bytes(der[pos + 2 : pos + 2 + size], "big").to_bytes(32, "big")
        pos += 2 + size
    return payload + "." + encode(raw)


def public_ip(value):
    address = ipaddress.ip_address(value)
    address = getattr(address, "ipv4_mapped", None) or address
    if (
        not address.is_global
        or address.is_multicast
        or address.is_reserved
        or address.is_loopback
        or address.is_link_local
        or address.is_unspecified
        or str(address) == "168.63.129.16"
    ):
        raise ValueError("Non-public destination")


def destination(url, offline=False):
    parsed = urlsplit(url)
    host = parsed.hostname
    if (
        parsed.scheme != "https"
        or not host
        or parsed.username is not None
        or "%" in host
        or host.rstrip(".").split(".")[-1] == "localhost"
    ):
        raise ValueError("Invalid HTTPS destination")
    port = parsed.port or 443
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal:
        public_ip(literal)
    if offline:
        return
    answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not answers:
        raise ValueError("Missing destination")
    for answer in answers:
        public_ip(answer[4][0])
    return answers


class PublicHTTPS(HTTPSHandler):
    def https_open(self, req):
        # Pin the validated address while keeping the hostname for TLS and Host.
        answers = destination(req.full_url)

        def connect(host, **kwargs):
            connection = HTTPSConnection(host, **kwargs)

            def dial(address, timeout, source_address):
                for family, kind, proto, _, endpoint in answers:
                    sock = socket.socket(family, kind, proto)
                    try:
                        sock.settimeout(timeout)
                        sock.connect(endpoint)
                        return sock
                    except OSError:
                        sock.close()
                raise OSError("Cannot connect to public destination")

            connection._create_connection = dial
            return connection

        return self.do_open(connect, req)


class HTTPSOnly(HTTPRedirectHandler):
    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        destination(newurl)
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected and req.get_method() == "HEAD":
            redirected.method = "HEAD"
        return redirected


def resources(path, jwt):
    url = API + path
    seen = set()
    while url:
        if not url.startswith(API) or url in seen:
            raise ValueError("Invalid ASC pagination")
        seen.add(url)
        req = Request(url)
        req.add_unredirected_header("Authorization", "Bearer " + jwt)
        with build_opener(ProxyHandler({}), PublicHTTPS(), HTTPSOnly()).open(
            req, timeout=30
        ) as response:
            page = json.load(response)
        yield from page["data"]
        url = page.get("links", {}).get("next")


def links(description):
    for line in re.sub(r":\s*\n\s*(?=https?://)", ": ", description).splitlines():
        start = 0
        for match in re.finditer(r"https?://[^\s<>]+", line):
            url = match.group().rstrip(".,;:)]")
            label = line[start : match.start()]
            start = match.end()
            if re.search(r"privacy", label + " " + url, re.IGNORECASE):
                yield "privacy", url
            elif re.search(
                r"terms of (use|service)|\beula\b", label, re.IGNORECASE
            ) or re.search(r"eula|/terms", url, re.IGNORECASE):
                yield "terms", url


def reachable(url, offline):
    if not re.fullmatch(r"https://[^/\s?#]+(?:[/?#]\S*)?", url):
        return False
    try:
        destination(url, offline)
        if offline:
            return True
        opener = build_opener(ProxyHandler({}), PublicHTTPS(), HTTPSOnly())
        for method in ("HEAD", "GET"):
            req = Request(
                url,
                method=method,
                headers={"User-Agent": "Frazzled-AppStore-Preflight/1.0"},
            )
            try:
                with opener.open(req, timeout=15) as response:
                    status = response.status
            except HTTPError as error:
                status = error.code
                error.close()
            if method == "GET" or status not in (403, 405, 501):
                return status == 200
    except (OSError, ValueError, HTTPException):
        return False


ACTIVE = {
    "PENDING_RELEASE",
    "PREPARE_FOR_SUBMISSION",
    "READY_FOR_REVIEW",
    "WAITING_FOR_REVIEW",
    "IN_REVIEW",
    "REJECTED",
    "DEVELOPER_REJECTED",
    "PENDING_DEVELOPER_RELEASE",
    "PENDING_APPLE_RELEASE",
    "WAITING_FOR_EXPORT_COMPLIANCE",
    "METADATA_REJECTED",
    "INVALID_BINARY",
    "ACCEPTED",
    "PROCESSING_FOR_DISTRIBUTION",
}
RETIRED = {
    "REMOVED_FROM_SALE",
    "DEVELOPER_REMOVED_FROM_SALE",
    "REPLACED_WITH_NEW_VERSION",
    "REMOVED_FROM_DISTRIBUTION",
    "DEVELOPER_REMOVED_FROM_DISTRIBUTION",
}


def state(item):
    attrs = item.get("attributes", {})
    return (
        attrs.get("appVersionState")
        or attrs.get("appInfoState")
        or attrs.get("state")
        or attrs.get("appStoreState")
    )


def newest(items):
    def order(item):
        attrs = item.get("attributes", {})
        return (
            attrs.get("createdDate") or "",
            tuple(map(int, re.findall(r"\d+", attrs.get("versionString") or ""))),
        )

    return sorted(items, key=order, reverse=True)[:1]


def select_versions(items, version_id):
    if version_id:
        return [item for item in items if item["id"] == version_id]
    current = [item for item in items if state(item) not in RETIRED]
    return newest([item for item in current if state(item) in ACTIVE] or current)


def live(app_id, get, offline=False, version_id=None):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", app_id):
        raise ValueError("Invalid app ID")
    app = f"v1/apps/{app_id}/"

    def products(path, locales):
        return list(get(path + "?include=" + locales + ",appStoreReviewScreenshot"))

    subs = [
        sub
        for group in get(app + "subscriptionGroups")
        for sub in products(
            "v1/subscriptionGroups/" + group["id"] + "/subscriptions",
            "subscriptionLocalizations",
        )
    ]
    iaps = products(app + "inAppPurchasesV2", "inAppPurchaseLocalizations")
    for items, key in [
        (subs, "subscriptionLocalizations"),
        (iaps, "inAppPurchaseLocalizations"),
    ]:
        for item in items:
            if item["attributes"]["state"] in {
                "READY_TO_SUBMIT",
                "WAITING_FOR_REVIEW",
                "MISSING_METADATA",
            }:
                rel = item.get("relationships", {})
                if not all(
                    rel.get(name, {}).get("data")
                    for name in (key, "appStoreReviewScreenshot")
                ):
                    yield (
                        SHOT,
                        item["id"] + ": add a localisation and review screenshot",
                    )
    if not subs:
        return
    privacy = {}
    versions = select_versions(list(get(app + "appStoreVersions")), version_id)
    infos = list(get(app + "appInfos"))
    editable = [i for i in infos if state(i) in ACTIVE]
    matching = [i for i in editable if versions and state(i) == state(versions[0])]
    for info in newest(
        matching
        or editable
        or [
            i
            for i in infos
            if state(i) in (None, "READY_FOR_SALE", "READY_FOR_DISTRIBUTION")
        ]
    ):
        for loc in get("v1/appInfos/" + info["id"] + "/appInfoLocalizations"):
            attrs = loc["attributes"]
            if attrs.get("privacyPolicyUrl"):
                privacy[info["id"], attrs["locale"]] = attrs["privacyPolicyUrl"]
    if not versions:
        yield EULA, "Select an existing App Store version"
    checked = {}
    for v in versions:
        vid = v["id"]
        locales = list(
            get("v1/appStoreVersions/" + vid + "/appStoreVersionLocalizations")
        )
        if not locales:
            yield EULA, vid + ": add a version localisation"
        for loc in locales:
            attrs = loc["attributes"]
            locale = attrs["locale"]
            where = vid + " " + locale
            urls = list(links(attrs.get("description") or ""))
            if attrs.get("privacyPolicyUrl"):
                urls.append(("privacy", attrs["privacyPolicyUrl"]))
            if not any(kind == "privacy" for kind, _ in urls):
                urls.extend(
                    ("privacy", u) for (_, lang), u in privacy.items() if lang == locale
                )
            for missing in sorted({"terms", "privacy"} - {kind for kind, _ in urls}):
                yield EULA, f"{where}: add a labelled HTTPS {missing} link"
            for kind, url in urls:
                if url not in checked:
                    checked[url] = reachable(url, offline)
                if not checked[url]:
                    yield EULA, f"{where}: fix {kind} URL (HTTPS 200 required) {url}"


def check_icon(path, marketing):
    data = path.read_bytes()
    if not data.startswith(PNG):
        return False
    pos = 8
    compressed = bytearray()
    while pos < len(data):
        size, kind = struct.unpack_from(">I4s", data, pos)
        end = pos + 8 + size
        if zlib.crc32(data[pos + 4 : end]) != struct.unpack_from(">I", data, end)[0]:
            return False
        body = data[pos + 8 : end]
        if pos == 8:
            if kind != b"IHDR":
                return False
            w, h, depth, colour, compression, filtering, interlace = struct.unpack(
                ">IIBBBBB", body
            )
            if not w or not h or (marketing and (w, h) != (1024, 1024)):
                return False
            if compression or filtering or interlace > 1 or colour not in (0, 2, 3):
                return False
        if kind == b"tRNS":
            return False
        if kind == b"IDAT":
            compressed.extend(body)
        if kind == b"IEND":
            decoder = zlib.decompressobj()
            pixels = decoder.decompress(compressed, 8 * 1024 * 1024)
            if depth not in {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8)}[colour]:
                return False
            stride = 1 + (w * depth * (3 if colour == 2 else 1) + 7) // 8
            if not interlace and (
                len(pixels) != h * stride or max(pixels[::stride]) > 4
            ):
                return False
            return bool(pixels and decoder.eof and size == 0 and end + 4 == len(data))
        pos = end + 4
    return False


def swift_code(source):
    """Mask comments and strings without moving line numbers."""
    result = list(source)
    i = depth = 0
    end = escape = ""
    while i < len(source):
        start = i
        if depth:
            if source.startswith("/*", i):
                depth += 1
                i += 2
            elif source.startswith("*/", i):
                depth -= 1
                i += 2
            else:
                i += 1
        elif end:
            if source.startswith(end, i):
                i += len(end)
                end = ""
            elif source.startswith(escape, i):
                i += len(escape) + 1
            else:
                i += 1
        elif source.startswith("//", i):
            i = source.find("\n", i)
            if i < 0:
                i = len(source)
        elif source.startswith("/*", i):
            depth = 1
            i += 2
        elif source[i] in '#"':
            while i < len(source) and source[i] == "#":
                i += 1
            if i == len(source) or source[i] != '"':
                continue
            hashes = source[start:i]
            quote = '"""' if source.startswith('"""', i) else '"'
            end = quote + hashes
            escape = "\\" + hashes
            i += len(quote)
        else:
            i += 1
            continue
        for n in range(start, min(i, len(source))):
            if source[n] != "\n":
                result[n] = " "
    return "".join(result)


def requires_debug(expr):
    """Every OR branch must require DEBUG. One AND conjunct suffices."""
    expr = expr.strip()
    depth = 0
    groups = [[]]
    start = 0
    for token in re.finditer(r"\(|\)|&&|\|\|", expr):
        op = token.group()
        if op == "(":
            depth += 1
        elif op == ")":
            depth -= 1
        elif depth == 0:
            groups[-1].append(expr[start : token.start()])
            start = token.end()
            if op == "||":
                groups.append([])
    if start:
        groups[-1].append(expr[start:])
        return all(any(requires_debug(part) for part in group) for group in groups)
    if expr.startswith("(") and expr.endswith(")"):
        return requires_debug(expr[1:-1])
    return expr == "DEBUG"


def launch_args(path):
    guards = []
    source = swift_code(path.read_text(encoding="utf-8", errors="replace"))
    reads = {
        source.count("\n", 0, m.start()) + 1
        for m in re.finditer(
            r"\bProcessInfo\s*\.\s*processInfo\s*\.\s*arguments\b", source
        )
    }
    for n, line in enumerate(source.splitlines(), 1):
        directive = re.match(r"\s*#(if|elseif|else|endif)\b(.*)", line)
        if directive:
            op, expr = directive.groups()
            if op != "if" and guards:
                guards.pop()
            if op != "endif":
                guards.append(requires_debug(expr))
        elif not any(guards) and n in reads:
            yield DEBUG, f"{path}:{n}: guard launch arguments with #if DEBUG"


def bundle(root):
    manifest = False
    for base, dirs, files in os.walk(root):
        dirs[:] = [
            d
            for d in dirs
            if d not in {".git", ".build", "Pods", "DerivedData", "Carthage"}
        ]
        folder = Path(base)
        manifest |= "PrivacyInfo.xcprivacy" in files
        for name in files:
            if name.endswith(".swift"):
                yield from launch_args(folder / name)
        if folder.suffix != ".appiconset":
            continue
        targets = set()
        if "Contents.json" in files:
            for item in json.loads((folder / "Contents.json").read_text())["images"]:
                if item.get("filename") and (
                    item.get("size") == "1024x1024"
                    or item.get("idiom") == "ios-marketing"
                ):
                    targets.add(item["filename"])
        for name in sorted(
            targets
            | {
                f
                for f in files
                if Path(f).suffix.lower() in {".png", ".jpg", ".jpeg", ".jfif"}
            }
        ):
            try:
                valid = check_icon(folder / name, name in targets)
            except (OSError, struct.error, zlib.error):
                valid = False
            if not valid:
                yield (
                    ICON,
                    f"{folder / name}: export a valid opaque PNG at the declared size (1024x1024 for marketing)",
                )
    if not manifest:
        yield MANIFEST, "Add PrivacyInfo.xcprivacy to the app source tree"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path)
    parser.add_argument("--app-id")
    parser.add_argument("--version-id")
    parser.add_argument(
        "--skip-network", action="store_true", help="Skip legal URL probes only"
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    errors = []
    try:
        if args.repo_root:
            errors.extend(bundle(args.repo_root))
        if args.app_id:
            jwt = token()
            errors.extend(
                live(
                    args.app_id,
                    lambda p: resources(p, jwt),
                    args.skip_network,
                    args.version_id,
                )
            )
        elif not args.repo_root or args.version_id:
            raise ValueError("Supply --repo-root or --app-id")
    except (
        HTTPException,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        OverflowError,
        subprocess.SubprocessError,
    ) as exc:
        errors.append(
            ("PREFLIGHT-ERROR", f"Check inputs, ASC credentials and response: {exc}")
        )
    findings = [{"rule": r, "message": m} for r, m in errors]
    if args.json:
        print(json.dumps({"passed": not errors, "findings": findings}))
    else:
        for rule, message in errors:
            print(f"{rule}: {message}")
        if not errors:
            print("App Store preflight passed")
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
