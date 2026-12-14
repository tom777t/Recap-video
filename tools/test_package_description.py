# -*- coding: utf-8 -*-
"""test_package_description.py - description.txt says what the video is and
whose film it is (pipeline/package.py).

  FULL          film_facts + rights.json -> title option, "recap and
                review", film (year), director, studio AND distributor
                (no duplicate), the official watch link, the credit line
  PLACEHOLDER   no watch_url -> a visible fill-in placeholder, never an
                invented link; no film_facts -> still written, the missing
                inputs named
  NO-FAIR-USE   the text never claims "fair use" or "no copyright
                infringement intended" (boilerplate that proves nothing)

    python tools/test_package_description.py
"""
from __future__ import annotations

import json
import shutil
import sys
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import config  # noqa: E402
from pipeline import package as PK  # noqa: E402

FACTS = {"title": "Lost in the Stars", "year": 2023, "director": "Cui Rui",
         "studio": "Example Pictures"}
RIGHTS = {"holders": ["Example Pictures", "Overseas Dist Co"],
          "watch_url": "https://example.com/watch"}


def main() -> int:
    res = []
    t = PK.description_text(FACTS, RIGHTS, "She Vanished on Their Honeymoon")
    want = ["She Vanished on Their Honeymoon", "recap and review",
            "Lost in the Stars (2023)", "Director: Cui Rui",
            "Studio / distributor: Example Pictures, Overseas Dist Co",
            "Watch the film: https://example.com/watch",
            "belong to Example Pictures, Overseas Dist Co"]
    miss = [w for w in want if w not in t]
    dup = t.count("Example Pictures,") > 2
    res.append(("FULL", not miss and not dup,
                f"missing {miss}" if miss else "all parts present, studio "
                "not listed twice"))

    name = "_selftest_desc"
    pdir = config.project_dir(name)
    shutil.rmtree(pdir, ignore_errors=True)
    pdir.mkdir(parents=True)
    try:
        (pdir / "rights.json").write_text(json.dumps({"holders": ["X Co"]}),
                                          encoding="utf-8")
        buf = StringIO()
        with redirect_stdout(buf):
            out = PK.write_description(name)
        text = out.read_text(encoding="utf-8")
        said = buf.getvalue()
        ok = (PK.WATCH_PLACEHOLDER in text and "http" not in text
              and "film_facts.json" in said and "watch_url" in said
              and "X Co" in text)
        res.append(("PLACEHOLDER", ok,
                    "placeholder shown, no invented link, missing inputs "
                    "named" if ok else f"{text!r} / {said!r}"))
    finally:
        shutil.rmtree(pdir, ignore_errors=True)

    low = (t + PK.description_text({}, {})).lower()
    bad = [w for w in ("fair use", "no copyright infringement",
                       "copyright disclaimer") if w in low]
    res.append(("NO-FAIR-USE", not bad, f"found {bad}" if bad else "clean"))

    fails = 0
    for n, ok, msg in res:
        print(f"  {'PASS' if ok else 'FAIL'}  {n:<12} {msg}")
        fails += 0 if ok else 1
    print("-" * 60)
    print(f"test_package_description: "
          f"{'all passed' if not fails else f'{fails} FAILURE(S)'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
