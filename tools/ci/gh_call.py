"""Run one gh command, show gh's own error text when it fails, and retry a transient failure.

  run_gh(["api", "repos/o/r/pulls/1"]) -> stdout, or raises GhError

Used by tools/openspec/approve_runs.py (.github #22) and tools/openspec/overlap.py (.github #32): both
ran gh with check=True and capture_output=True, so a failure printed a CalledProcessError traceback with
gh's stderr hidden, and nothing retried.

A failure whose text names an HTTP 4xx status (gh prints "HTTP 404" and similar) is final, since a
second try gets the same answer; 408 and 429 are the exceptions and are retried. Anything else (a 5xx,
a timeout, a dropped connection, a GraphQL error) is retried up to `retries` times, waiting `wait`
seconds and then twice that.
"""
import re
import subprocess
import sys
import time

FINAL = re.compile(r"\bHTTP 4(?!08|29)\d\d\b")


class GhError(RuntimeError):
    """gh failed; the message carries the command, the exit code and gh's own error text."""


def describe(args, proc):
    text = " ".join((proc.stderr or proc.stdout or "").split())
    return f"gh {' '.join(args)} failed (exit {proc.returncode}): {text[:500] or 'no output'}"


def run_gh(args, retries=2, wait=5, sleep=time.sleep, runner=subprocess.run, log=sys.stderr):
    """stdout of `gh <args>`; raises GhError after a final failure."""
    for attempt in range(retries + 1):
        proc = runner(["gh", *args], capture_output=True, text=True)
        if proc.returncode == 0:
            return proc.stdout
        message = describe(args, proc)
        if FINAL.search(message) or attempt == retries:
            raise GhError(message)
        delay = wait * (2 ** attempt)
        print(f"{message}; retrying in {delay}s ({attempt + 1} of {retries})", file=log)
        sleep(delay)
    raise GhError(f"gh {' '.join(args)} failed")  # not reached
