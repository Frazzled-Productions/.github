import hashlib, html, json, os, subprocess, tempfile
from collections import Counter
from pathlib import Path


def ignore_patterns(value):
    """Split only at commas outside brace expansions."""
    depth = start = 0
    for index, char in enumerate(value):
        if char == "{":
            depth += 1
        elif char == "}" and depth:
            depth -= 1
        elif char == "," and not depth:
            pattern = value[start:index].strip()
            if pattern:
                yield pattern
            start = index + 1
    if value[start:].strip():
        yield value[start:].strip()


def main():
    opts = json.loads(os.environ["OPTIONS"])
    scanner = Path(__file__).resolve().parent / "duplication/node_modules/.bin/jscpd"
    head = (Path.cwd() / "head").resolve()
    base = (Path.cwd() / "base").resolve() if os.environ["HAS_BASE"] == "true" else None
    paths = [p.strip() for p in opts["paths"].splitlines() if p.strip()]
    limit = opts["baseline-count"]
    for key, minimum in [("min-lines", 1), ("min-tokens", 1), ("baseline-count", -1)]:
        if type(opts[key]) != int or opts[key] < minimum:
            raise ValueError(f"Invalid {key}")
    if not paths:
        raise ValueError("Supply at least one source path")

    def local(root, path):
        target = (root / path).resolve()
        target.relative_to(root)
        return target

    def scan(root):
        sources = []
        for path in paths:
            if local(root, path).exists():
                sources.append(str(local(root, path)))
            elif root == head:
                raise ValueError(f"Missing source path {path}")
        if not sources:
            return []
        ignored = [
            "**/{.git,node_modules,build,.build,dist,out,coverage,DerivedData,Pods,.next,.venv,venv,openspec,docs}/**",
            "**/{tests,test,*Tests,__tests__,__snapshots__,snapshots,Snapshots,Previews,Preview Content,generated,Generated}/**",
            "**/{*.test.*,*.spec.*,test_*.py,*_test.py,*Tests.swift,*Test.swift,*Preview*.swift,*.snap,*.generated.*,*.g.*,*.min.js,*.d.ts}",
            *ignore_patterns(opts["ignore"]),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.json"
            config.write_text(json.dumps({"ignore": ignored}))
            subprocess.run([
                scanner, "--config", config, "--silent", "--absolute", "--noSymlinks",
                "--format", "swift,typescript,tsx,javascript,jsx,python",
                "--max-lines", "100000", "--max-size", "5mb",
                "--min-lines", str(opts["min-lines"]), "--min-tokens", str(opts["min-tokens"]),
                "--reporters", "json", "--output", tmp, *sources
            ], cwd=tmp, check=True)
            report = Path(tmp) / "jscpd-report.json"
            # jscpd exits successfully without a report for an empty source set.
            if not report.exists():
                print(f"::warning::No eligible sources in {root.name}")
                return []
            duplicates = json.loads(report.read_text())["duplicates"]
            for clone in duplicates:
                for side in ("firstFile", "secondFile"):
                    clone[side]["name"] = str(Path(clone[side]["name"]).relative_to(root))
            return duplicates

    def fingerprint(clone):
        names = sorted(clone[k]["name"] for k in ("firstFile", "secondFile"))
        return hashlib.sha256(json.dumps([names, clone["fragment"]]).encode()).hexdigest()

    if opts["baseline-file"]:
        try:
            path = local(base or head, opts["baseline-file"])
            text = path.read_text(encoding="utf-8").strip()
            if not text:
                raise ValueError("empty file, use [] for zero clones")
            saved = json.loads(text)
            if not isinstance(saved, list) or not all(isinstance(s, str) for s in saved):
                raise ValueError("expected a JSON array of fingerprints")
            allowed = Counter(saved)
        except (OSError, ValueError) as exc:
            warn = opts["warn-only"]
            message = f"Cannot load baseline-file {opts['baseline-file']!r}: {exc}"
            message = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
            print(f"::{'warning' if warn else 'error'}::{message}")
            if not warn:
                raise SystemExit(1)
            print("Scanning with an empty allowance.")
            allowed = Counter()
    else:
        allowed = Counter(map(fingerprint, scan(base))) if base else Counter()

    clones = scan(head)
    current = list(map(fingerprint, clones))
    added = 0
    rows = []
    for clone, key in zip(clones, current):
        new = allowed[key] <= 0
        allowed[key] -= 1
        added += new
        pair = [f"{f['name']}:{f['start']}-{f['end']}" for f in
                (clone["firstFile"], clone["secondFile"])]
        rows.append(("NEW " if new else "    ") + " ↔ ".join(pair))

    failed = added or (limit >= 0 and len(clones) > limit)
    title = f"{added} new clones, {len(clones)} total"
    if limit >= 0:
        title += f", ceiling {limit}"
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        print("##", title, file=summary)
        print("Extract shared logic from these pairs.", file=summary)
        print("<pre>", html.escape("\n".join(rows)), "</pre>", file=summary)
        print("<details><summary>Current baseline JSON</summary>\n\n```json", file=summary)
        print(json.dumps(sorted(current), indent=2), file=summary)
        print("```\n</details>", file=summary)
    if failed:
        warn = opts["warn-only"]
        print(f"::{'warning' if warn else 'error'}::{title}. See the job summary for file pairs.")
        raise SystemExit(0 if warn else 1)


if __name__ == "__main__":
    main()
