# -*- coding: utf-8 -*-
"""test_line_endings.py - the repository is LF, on every machine.

config/voice_profiles.json was committed with CRLF (written by Python's text
mode on Windows). With the owner's core.autocrlf=true, `git pull` then
refused over a "local change" to that file that was the same text, and
`git status` printed CRLF warnings, which ended run.ps1 under PowerShell 5.1.

  ATTRIBUTES   .gitattributes says `* text=auto eol=lf` and marks media as
               binary; a copy without the eol rule fails
  INDEX-LF     no tracked text file is stored with CRLF or mixed endings
               (`git ls-files --eol`); the listing taken before this fix,
               with config/voice_profiles.json at i/crlf, fails

    python tools/test_line_endings.py
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def attr_problems(text: str) -> list:
    probs = []
    rules = [ln.split("#", 1)[0].split() for ln in text.splitlines()]
    rules = [r for r in rules if r]
    if not any(r[0] == "*" and "text=auto" in r[1:] and "eol=lf" in r[1:]
               for r in rules):
        probs.append("no `* text=auto eol=lf` rule")
    for ext in ("mp3", "mp4", "wav", "png", "jpg"):
        if not any(r[0] == f"*.{ext}" and "binary" in r[1:] for r in rules):
            probs.append(f"*.{ext} not binary")
    return probs


def index_problems(listing: str) -> list:
    """`git ls-files --eol` lines whose INDEX side is crlf or mixed."""
    out = []
    for ln in listing.splitlines():
        m = re.match(r"i/(\S+)\s+w/\S+\s+attr/\S*(?:\s+\S+)*\s+\t?(.+)$", ln)
        if not m:
            m = re.match(r"i/(\S+).*\t(.+)$", ln)
        if m and m.group(1) in ("crlf", "mixed"):
            out.append(f"{m.group(2).strip()} (i/{m.group(1)})")
    return out


def main() -> int:
    res = []
    ga = ROOT / ".gitattributes"
    text = ga.read_text(encoding="utf-8") if ga.exists() else ""
    good = attr_problems(text)
    bad = attr_problems(re.sub(r"eol=lf", "", text))
    res.append(("ATTRIBUTES", not good and bool(bad),
                f".gitattributes: {good or 'LF + media binary'}; "
                f"without eol rule -> {bad[:1]}"))

    try:
        listing = subprocess.run(["git", "ls-files", "--eol"], cwd=ROOT,
                                 capture_output=True, encoding="utf-8",
                                 errors="replace").stdout
    except OSError:
        listing = ""
    before = ("i/lf    w/lf    attr/                 \tpipeline/draft.py\n"
              "i/crlf  w/crlf  attr/                 \tconfig/voice_profiles.json\n")
    good = index_problems(listing)
    bad = index_problems(before)
    ran = bool(listing.strip())
    res.append(("INDEX-LF", ran and not good and bool(bad),
                (f"index: {good or 'all LF'}" if ran else
                 "NOT RUN: no git listing here")
                + f"; the listing before the fix -> {bad}"))

    fails = 0
    for name, ok, msg in res:
        print(f"  {'PASS' if ok else 'FAIL'}  {name:<11} {msg}")
        fails += 0 if ok else 1
    print("-" * 60)
    print(f"test_line_endings: "
          f"{'all passed' if not fails else f'{fails} FAILURE(S)'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
