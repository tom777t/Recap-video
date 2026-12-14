# -*- coding: utf-8 -*-
"""test_repeat_classes.py - which near-identical pairs are a REPEAT-SCENE
finding (pipeline/dupe_check.classify).

Fixture: the 19 pairs the check listed on Lost in the Stars' final.mp4
(26 Nov), each looked at frame by frame, with the time frame of the beat on
screen at each moment. None was a defect: 10 same-scene coverage (8-21 s
apart), 8 different pictures at hamming 6-10, and one identical shot 492 s
apart that the film's own flashback replays under a line saying "In
flashback".

  LITS-NONE      all 19 classified, 0 findings (the old rule made 19)
  REPEAT         a far exact copy with no time-frame change is a finding
  RECALL         the same copy where the later moment is a past/imagined
                 beat is a recall, not a finding - either direction
  SAME-SCENE     a copy 12 s apart is coverage of one scene
  SIMILAR        a far pair at hamming 6 is listed as similar, not a finding
  RENDER-WIRING  render passes the beat time frame into dupe_check.check
                 and reports only class 'repeat' as findings

    python tools/test_repeat_classes.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from pipeline import dupe_check as D  # noqa: E402

# (a, b, hamming, frame at a, frame at b, what the eye saw)
LITS = [
    (342, 834, 0, "now", "past", "same shot: the film's flashback"),
    (827, 836, 2, None, "past", "same angle, one scene"),
    (15, 27, 4, None, None, "intro, one shot continuing"),
    (1073, 1081, 4, None, "past", "one beach scene"),
    (728, 820, 6, "now", None, "same room, different moment"),
    (310, 320, 6, "now", None, "shot/reverse-shot"),
    (72, 398, 8, "now", "now", "different pictures"),
    (957, 967, 8, None, "now", "skyline vs a room"),
    (125, 134, 8, "now", "now", "one scene"),
    (11, 19, 8, None, None, "intro"),
    (68, 1216, 10, "now", "now", "different pictures"),
    (441, 1144, 10, "now", "now", "different pictures"),
    (848, 1144, 10, None, "now", "different pictures"),
    (378, 663, 10, "past", "past", "different pictures"),
    (674, 936, 10, "past", "past", "different pictures"),
    (299, 320, 10, None, None, "one scene"),
    (215, 234, 10, "now", "now", "one scene"),
    (299, 310, 10, None, "now", "one scene"),
    (1135, 1143, 10, None, None, "one scene"),
]


def _pair(a, b, d):
    return {"a": float(a), "b": float(b), "distance": d,
            "gap": float(b - a)}


def _frames(fa, fb, a, b):
    return lambda t: fa if abs(t - a) < 0.5 else (fb if abs(t - b) < 0.5
                                                  else None)


def main() -> int:
    res = []
    cls = [D.classify(_pair(a, b, d), _frames(fa, fb, a, b))
           for a, b, d, fa, fb, _w in LITS]
    old = sum(1 for _a, _b, d, *_ in LITS if d <= D.MAX_DISTANCE)
    counts = {c: cls.count(c) for c in sorted(set(cls))}
    res.append(("LITS-NONE", "repeat" not in cls and old == 19,
                f"{counts}; the old rule made {old} findings"))
    now = lambda t: "now"                                     # noqa: E731
    res.append(("REPEAT", D.classify(_pair(100, 400, 0), now) == "repeat"
                and D.classify(_pair(100, 400, 0), None) == "repeat",
                "far exact copy, no time-frame change -> repeat"))
    r1 = D.classify(_pair(100, 400, 1), _frames("now", "past", 100, 400))
    r2 = D.classify(_pair(100, 400, 1), _frames("imagined", "now", 100, 400))
    r3 = D.classify(_pair(100, 400, 1), _frames("past", "past", 100, 400))
    res.append(("RECALL", r1 == "recall" and r2 == "recall"
                and r3 == "repeat",
                f"now->past {r1}, imagined->now {r2}, past->past {r3}"))
    res.append(("SAME-SCENE", D.classify(_pair(15, 27, 0), now)
                == "same-scene", "12 s apart -> same-scene"))
    res.append(("SIMILAR", D.classify(_pair(100, 400, 6), now) == "similar",
                "hamming 6, 300 s apart -> similar"))
    src = (ROOT / "pipeline" / "render.py").read_text(encoding="utf-8")
    wired = ("frame_at=_frame_at" in src
             and 'if d.get("class") == "repeat"' in src)
    res.append(("RENDER-WIRING", wired,
                "time frame passed in; only repeats are findings" if wired
                else "render does not pass frames or reports every pair"))

    fails = 0
    for n, ok, msg in res:
        print(f"  {'PASS' if ok else 'FAIL'}  {n:<14} {msg}")
        fails += 0 if ok else 1
    print("-" * 60)
    print(f"test_repeat_classes: "
          f"{'all passed' if not fails else f'{fails} FAILURE(S)'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
