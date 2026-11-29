# -*- coding: utf-8 -*-
"""test_film_reuse.py - length is free; how much of the FILM is shown is not.

Owner, 29 Nov: "runtime band nên tùy ... ở một mức nào đó mà không bị
YouTube hay legal authority xem là cop hết toàn bộ resources". The minutes
are a target; what blocks is the share of the film on screen; the render
reports film shown / unnarrated / longest raw run (pipeline/reuse.py).

  UNION-ONCE          overlapping windows are counted once
  UNNARRATED-RUNS     holds and film_speaks add up; consecutive ones join
                      into one run; a narrated line breaks the run
  SHIPPED-INSIDE      the shipped films' film-shown shares (7.1-21.5%) are
                      inside the bar; 30% of a film is not
  PLAN-LIMIT-ONLY     a plan past the minutes target but under the share
                      limit is valid; past the limit it is sent back
  RENDER-REPORTS      the render's final report carries [FILM-REUSE], never
                      fatal

    python tools/test_film_reuse.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import config  # noqa: E402
from pipeline import reuse as R  # noqa: E402


def main() -> int:
    res = []
    u = R.union_seconds([(10, 20), (15, 25), (40, 45), (44, 46)])
    res.append(("UNION-ONCE", abs(u - 21.0) < 1e-9, f"{u} s (want 21)"))

    lines = [{"narration": "a"}, {"narration": "", "narration_silence_seconds":
             2.0}, {"narration": "", "film_speaks_seconds": 14.9},
             {"narration": "b"}, {"narration": "",
                                  "narration_silence_seconds": 6.0}]
    q, run = R.unnarrated(lines)
    res.append(("UNNARRATED-RUNS", abs(q - 22.9) < 1e-9
                and abs(run - 16.9) < 1e-9,
                f"{q:.1f} s unnarrated, longest {run:.1f} s (want 22.9, "
                f"16.9)"))

    film = 7200.0
    ok_ship = all(not [p for p in R.problems(
        R.measure([(0, film * pct / 100)], [], film, 1200.0), config)
        if "of the film" in p] for pct in (7.1, 13.2, 17.2, 21.5))
    over = [p for p in R.problems(R.measure([(0, film * 0.30)], [], film,
                                            1200.0), config)
            if "of the film" in p]
    res.append(("SHIPPED-INSIDE", ok_ship and bool(over),
                f"7.1-21.5% inside the {config.RECAP_FILM_SHARE_MAX:.0f}% "
                f"bar; 30%: {over[0][:60] if over else 'NOT flagged'}"))

    import write_plan as WP
    from pipeline import draft as D
    saved = D._film_duration
    D._film_duration = lambda project: 7200.0           # a 120-min film
    try:
        lo, hi = WP.word_band("x")
        lim = WP.word_limit("x")

        def viol(total):
            plan = {"acts": [{"act": 1, "word_budget": total}]}
            v = WP.validate_plan(plan, "x", ROOT, {1: []})
            return [x for x in v if "word budgets total" in x]
        past_target = viol(hi + 400)
        past_limit = viol(lim + 50)
    finally:
        D._film_duration = saved
    res.append(("PLAN-LIMIT-ONLY", hi < hi + 400 < lim and not past_target
                and bool(past_limit),
                f"target {lo}-{hi}, limit {lim} words: {hi + 400} accepted, "
                f"{lim + 50} sent back ({past_limit[:1]})"))

    src = (ROOT / "pipeline" / "render.py").read_text(encoding="utf-8")
    i = src.find('_rep.add("FILM-REUSE", not _rp')
    res.append(("RENDER-REPORTS", i > 0 and "fatal=False" in src[i:i + 900],
                "the final report carries FILM-REUSE, not fatal"))
    bad = 0
    for name, ok, msg in res:
        print(f'{"PASS" if ok else "FAIL"}  {name:<16} {msg}')
        bad += not ok
    print("-" * 60)
    print("test_film_reuse: all pass" if not bad else
          f"test_film_reuse: {bad} FAILURE(S)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
