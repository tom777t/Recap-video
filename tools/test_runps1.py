# -*- coding: utf-8 -*-
"""test_runps1.py - run.ps1 is checked as text, since no PowerShell runs here.

The owner runs run.ps1 in Windows PowerShell 5.1 with
$ErrorActionPreference = 'Stop'. There, any stderr line from a native command
whose stderr is REDIRECTED (2>&1, 2>$null) becomes a terminating
NativeCommandError: one "warning: LF will be replaced by CRLF" from
`git status` ended the script on its first screen. Every 2> therefore lives
inside Invoke-Native, which lowers the preference only around the call.

  STDERR-ONLY-IN-HELPER  every 2> redirect is inside function Invoke-Native,
                         and that function sets 'Continue' before it; the
                         previous run.ps1 (bare 2> on git / python) fails it
  BALANCED               (), {}, [] balance outside strings and comments;
                         every quote and here-string closes; a copy with one
                         '}' removed, and one with an open quote, fail it
  DEFINED-BEFORE-USE     every function the script calls is defined above
                         its first call (a PowerShell script runs top-down);
                         a copy that calls Invoke-Native first fails it
  PYTHON-C-QUOTES        no double quote in Python code given to python -c:
                         PS 5.1 drops a " inside a native argument, so
                         sys.path.insert(0, ".") arrives as (0, .); three
                         controls (array form, "..." form, @"..."@ form)
                         are caught
  ASCII-ONLY             no byte above 127: PS 5.1 reads a BOM-less script
                         as the ANSI code page, so a Vietnamese letter in a
                         string turns into mojibake or breaks the quoting;
                         a copy with one accented letter fails it

    python tools/test_runps1.py
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

RUNPS1 = ROOT / "run.ps1"


# --------------------------------------------------------------------------- #
# a small PowerShell lexer: just enough to tell code from strings/comments
# --------------------------------------------------------------------------- #
def code_mask(src: str) -> tuple[str, list]:
    """Return (mask, problems). mask has every character that is inside a
    string or a comment replaced by a space (newlines kept), so brackets and
    redirects can be read from code alone."""
    out = list(src)
    probs: list = []
    i, n = 0, len(src)

    def blank(a: int, b: int) -> None:
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        c = src[i]
        # here-strings: @' ... '@ / @" ... "@ with the closer at a line start
        if c == "@" and i + 1 < n and src[i + 1] in "'\"":
            q = src[i + 1]
            j = i + 2
            while j < n and src[j] in " \t":
                j += 1
            if j < n and src[j] in "\r\n":
                m = re.compile(r"(?m)^" + re.escape(q) + "@").search(src, j)
                if not m:
                    probs.append(f"here-string opened at char {i} never closes")
                    blank(i, n)
                    break
                blank(i, m.end())
                i = m.end()
                continue
        if c == "<" and src.startswith("<#", i):
            j = src.find("#>", i + 2)
            if j < 0:
                probs.append(f"block comment at char {i} never closes")
                blank(i, n)
                break
            blank(i, j + 2)
            i = j + 2
            continue
        if c == "#":
            j = src.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
            continue
        if c == "`":                      # escape: the next char is literal
            blank(i, i + 2)
            i += 2
            continue
        if c == "'":
            j = i + 1
            while True:
                k = src.find("'", j)
                if k < 0:
                    probs.append(f"single quote at char {i} never closes")
                    blank(i, n)
                    return "".join(out), probs
                if k + 1 < n and src[k + 1] == "'":   # '' is a literal '
                    j = k + 2
                    continue
                break
            blank(i, k + 1)
            i = k + 1
            continue
        if c == '"':
            j = i + 1
            while j < n:
                if src[j] == "`":
                    j += 2
                    continue
                if src[j] == '"':
                    if j + 1 < n and src[j + 1] == '"':   # "" is a literal "
                        j += 2
                        continue
                    break
                j += 1
            if j >= n:
                probs.append(f"double quote at char {i} never closes")
                blank(i, n)
                break
            blank(i, j + 1)
            i = j + 1
            continue
        i += 1
    return "".join(out), probs


def balance(src: str) -> list:
    mask, probs = code_mask(src)
    pairs = {")": "(", "}": "{", "]": "["}
    stack: list = []
    for k, ch in enumerate(mask):
        if ch in "({[":
            stack.append((ch, k))
        elif ch in ")}]":
            if not stack or stack[-1][0] != pairs[ch]:
                line = src.count("\n", 0, k) + 1
                probs.append(f"unmatched '{ch}' on line {line}")
                return probs
            stack.pop()
    for ch, k in stack:
        probs.append(f"'{ch}' on line {src.count(chr(10), 0, k) + 1} "
                     f"never closes")
    return probs


def functions(src: str) -> dict:
    """name -> (start, end) char span of each `function Name ... { }`."""
    mask, _ = code_mask(src)
    out = {}
    for m in re.finditer(r"(?im)^\s*function\s+([A-Za-z][\w-]*)", mask):
        j = mask.find("{", m.end())
        depth, k = 0, j
        while k < len(mask):
            if mask[k] == "{":
                depth += 1
            elif mask[k] == "}":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        out[m.group(1)] = (m.start(), k + 1)
    return out


def stray_redirects(src: str) -> list:
    mask, _ = code_mask(src)
    spans = functions(src)
    helper = spans.get("Invoke-Native")
    probs = []
    if helper:
        body = mask[helper[0]:helper[1]]
        first_redirect = body.find("2>")
        sets = src[helper[0]:helper[1]].find("$ErrorActionPreference = 'Continue'")
        if first_redirect >= 0 and (sets < 0 or sets > first_redirect):
            probs.append("Invoke-Native redirects stderr before setting "
                         "$ErrorActionPreference = 'Continue'")
    for m in re.finditer(r"2>", mask):
        if helper and helper[0] <= m.start() < helper[1]:
            continue
        line = src.count("\n", 0, m.start()) + 1
        probs.append(f"line {line}: {src.splitlines()[line - 1].strip()[:90]}")
    return probs


def used_before_defined(src: str) -> list:
    mask, _ = code_mask(src)
    spans = functions(src)
    probs = []
    for name, (start, _end) in spans.items():
        for m in re.finditer(r"(?<![\w$-])" + re.escape(name) + r"(?![\w-])",
                             mask):
            if m.start() >= start:
                break
            # a call inside ANOTHER function's body runs only when that
            # function is called, which is checked on its own
            inside = any(a <= m.start() < b for nm, (a, b) in spans.items()
                         if nm != name)
            if not inside:
                line = mask.count("\n", 0, m.start()) + 1
                probs.append(f"{name} called on line {line}, defined later")
                break
    return probs


def _arg_after(src: str, i: int) -> tuple[str, str] | None:
    """(quote kind, content) of the PowerShell string literal starting at
    or after index i (spaces skipped)."""
    n = len(src)
    while i < n and src[i] in " \t":
        i += 1
    if src.startswith("@\"", i) or src.startswith("@'", i):
        q = src[i + 1]
        m = re.compile(r"(?m)^" + re.escape(q) + "@").search(src, i + 2)
        return (("@" + q), src[i + 2:m.start()] if m else src[i + 2:])
    if i < n and src[i] in "'\"":
        q = src[i]
        j = i + 1
        while j < n:
            if q == '"' and src[j] == "`":
                j += 2
                continue
            if src[j] == q:
                if j + 1 < n and src[j + 1] == q:
                    j += 2
                    continue
                break
            j += 1
        return (q, src[i + 1:j])
    return None


def python_c_quotes(src: str) -> list:
    """Python code handed to `python -c` that carries a double quote.
    Windows PowerShell 5.1 does not escape a " inside an argument to a
    native program: python receives the code with the quote gone, and
    `sys.path.insert(0, ".")` arrives as `sys.path.insert(0, .)`."""
    mask, _ = code_mask(src)
    probs = []
    # `python -c X` is code (read from the mask); the array form
    # `python @('-c', X)` has '-c' inside a string, so it is read from the
    # source and kept only where `python @(` itself is code
    hits = list(re.finditer(r"python\s+-c\b", mask))
    hits += [m for m in re.finditer(r"python\s+@\(\s*'-c'\s*,", src)
             if mask[m.start():m.start() + 6] == "python"]
    for m in hits:
        got = _arg_after(src, m.end())
        if not got:
            continue
        kind, body = got
        # in a '...' literal, '' is one quote; in "..." `" and "" are quotes
        text = body.replace("''", "'") if kind in ("'", "@'") else body
        if '"' in text:
            line = src.count("\n", 0, m.start()) + 1
            probs.append(f"line {line}: python -c code contains a double "
                         f"quote")
    return probs


def non_ascii(raw: bytes) -> list:
    out = []
    for k, line in enumerate(raw.split(b"\n"), 1):
        if any(b > 127 for b in line):
            out.append(f"line {k}")
    return out


# --------------------------------------------------------------------------- #
def main() -> int:
    raw = RUNPS1.read_bytes()
    src = raw.decode("utf-8")
    res = []

    # ---- STDERR-ONLY-IN-HELPER -----------------------------------------
    now = stray_redirects(src)
    prev = None
    try:
        prev = subprocess.run(["git", "show", "4e9f5a5:run.ps1"], cwd=ROOT,
                              capture_output=True, encoding="utf-8",
                              errors="replace").stdout or None
    except OSError:
        prev = None
    if prev is None:     # no git history here: a fixture with the old shape
        prev = ("$dirty = @(git status --porcelain 2>$null)\n"
                "python tools\\x.py 2>&1 | Select-Object -Last 3\n")
    prev_hits = stray_redirects(prev)
    res.append(("STDERR-ONLY-IN-HELPER", not now and bool(prev_hits),
                f"run.ps1: {now or 'none outside Invoke-Native'}; the "
                f"previous run.ps1 has {len(prev_hits)} bare redirect(s)"))

    # ---- BALANCED --------------------------------------------------------
    good = balance(src)
    k = src.rfind("}")
    bad1 = balance(src[:k] + src[k + 1:])
    bad2 = balance(src + "\nWrite-Host 'not closed\n")
    res.append(("BALANCED", not good and bool(bad1) and bool(bad2),
                f"run.ps1: {good or 'balanced'}; one '}}' removed -> "
                f"{bad1[:1]}; open quote -> {bad2[:1]}"))

    # ---- DEFINED-BEFORE-USE ---------------------------------------------
    good = used_before_defined(src)
    bad = used_before_defined("Invoke-Native git @('x')\n"
                              "function Invoke-Native { param($a) }\n")
    res.append(("DEFINED-BEFORE-USE", not good and bool(bad),
                f"run.ps1: {good or 'every call after its definition'}; "
                f"control -> {bad}"))

    # ---- PYTHON-C-QUOTES ---------------------------------------------------
    good = python_c_quotes(src)
    bad = python_c_quotes(
        "Invoke-Native python @('-c', 'import sys; sys.path.insert(0, \".\")', $P)\n"
        "$x = python -c \"print(`\"hi`\")\"\n"
        "$y = python -c @\"\nprint(\"a\")\n\"@\n")
    res.append(("PYTHON-C-QUOTES", not good and len(bad) == 3,
                f"run.ps1: {good or 'no double quote in python -c code'}; "
                f"controls -> {len(bad)}/3 caught"))

    # ---- ASCII-ONLY -------------------------------------------------------
    good = non_ascii(raw)
    bad = non_ascii(raw + "\nWrite-Host 'Chạy'\n".encode("utf-8"))
    res.append(("ASCII-ONLY", not good and bool(bad),
                f"run.ps1: {good or 'ascii'}; control -> {bad}"))

    fails = 0
    for name, ok, msg in res:
        print(f"  {'PASS' if ok else 'FAIL'}  {name:<22} {msg}")
        fails += 0 if ok else 1
    print("-" * 60)
    print(f"test_runps1: {'all passed' if not fails else f'{fails} FAILURE(S)'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
