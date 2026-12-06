#!/usr/bin/env python3
"""The check every agent runs before it pushes to main. Exit 0 = safe to push.

  python3 rebuild/tools/loop_guard.py [--base origin/main]

Refuses when the change since --base:
  - touches anything outside rebuild/ and sync/loop/ (wb_AHSnipe, data, other files)
  - edits a locked file (this guard, rebuild/LOOP.md)
  - removes or changes a line in a safety test (new tests may be added)
  - changes a hard limit in wb_Trader's core (LEAVE, LIVE_CAP, the ARM_* limits)
  - changes more than MAX_LINES lines (keep each push small enough to undo)
  - has a commit whose message doesn't start with "loop:"
and runs rebuild/tests/run_all.py, which must pass.
Standard library only.
"""
import argparse
import os
import re
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
ALLOWED = ("rebuild/", "sync/loop/")
LOCKED = ("rebuild/tools/loop_guard.py", "rebuild/LOOP.md")
APPEND_ONLY = ("rebuild/tests/test_core.py", "rebuild/tests/test_shell.py")
HARD_LIMITS = re.compile(r"^\s*(LEAVE|LIVE_CAP|ARM_BUY_MIN|ARM_BUY_MAX|ARM_MARKUP_MAX|ARM_AGE_MIN|ARM_AGE_MAX)\s*=")
CORE = "rebuild/wb_Trader/core.lua"
MAX_LINES = 400


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def check(base):
    problems = []
    files = [f for f in git("diff", "--name-only", base, "HEAD").splitlines() if f]
    for f in files:
        if not f.startswith(ALLOWED):
            problems.append(f"outside rebuild/ and sync/loop/: {f}")
        if f in LOCKED:
            problems.append(f"locked file changed: {f}")
    changed = 0
    for f in files:
        diff = git("diff", "--unified=0", base, "HEAD", "--", f)
        for line in diff.splitlines():
            if line.startswith(("+++", "---")):
                continue
            if line.startswith(("+", "-")):
                changed += 1
            if f in APPEND_ONLY and line.startswith("-"):
                problems.append(f"safety test line removed or changed in {f}: {line[1:].strip()[:70]}")
            if f == CORE and line.startswith(("+", "-")) and HARD_LIMITS.match(line[1:]):
                problems.append(f"hard limit changed in core: {line[1:].strip()}")
    if changed > MAX_LINES:
        problems.append(f"{changed} lines changed; at most {MAX_LINES} per push")
    for msg in git("log", "--format=%s", f"{base}..HEAD").splitlines():
        if not msg.startswith("loop:"):
            problems.append(f'commit message must start with "loop:": {msg[:60]}')
    tests = subprocess.run([sys.executable, os.path.join(ROOT, "rebuild", "tests", "run_all.py")],
                           cwd=ROOT, capture_output=True, text=True)
    if tests.returncode != 0:
        problems.append("tests failed:\n" + (tests.stdout + tests.stderr)[-1500:])
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="origin/main")
    a = ap.parse_args(argv)
    problems = check(a.base)
    if problems:
        print("REFUSED")
        for p in problems:
            print(" -", p)
        return 1
    print("OK to push")
    return 0


if __name__ == "__main__":
    sys.exit(main())
