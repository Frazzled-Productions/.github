"""Compare raw Swift diagnostics, or print a sorted baseline with --snapshot."""

import argparse
from collections import Counter
from pathlib import Path
import re
import sys


def diagnostics(lines, root):
    for raw in lines:
        line = re.sub(r"\x1b\[[0-9;]*m", "", raw).strip()
        # Match the diagnostic prefix only, never embedded text in notes or excerpts.
        if re.match(r"^(?:(?!(?:note|error):)[^:|│]+(?::\d+(?::\d+)?)?:\s*)?warning:", line):
            yield line.replace(str(root) + "/", "")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", action="store_true")
    parser.add_argument("log", type=Path)
    parser.add_argument("baseline", nargs="?", default="")
    args = parser.parse_args()
    if not args.log.stat().st_size:
        sys.exit("Empty build log")
    with args.log.open(errors="replace") as stream:
        current = Counter(diagnostics(stream, Path.cwd()))
    if args.snapshot:
        for entry in sorted(current.elements()):
            print(entry)
        return
    allowed = Counter()
    if args.baseline:
        allowed.update(line for line in Path(args.baseline).read_text().splitlines()
                       if line.strip() and not line.lstrip().startswith("#"))
    added, fixed = current - allowed, allowed - current
    print(f"Swift warnings: {sum(current.values())} total, "
          f"{sum(added.values())} new, {sum(fixed.values())} removed")
    for entry in sorted(added.elements()):
        print(f"NEW {entry}")
    for entry in sorted(fixed.elements()):
        print(f"REMOVED {entry}")
    if added:
        sys.exit("::error::New Swift warnings detected")


if __name__ == "__main__":
    main()
