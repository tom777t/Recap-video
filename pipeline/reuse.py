# -*- coding: utf-8 -*-
"""reuse.py - how much of the film the recap puts on screen.

Owner, 29 Nov: the recap's LENGTH is the film's business ("runtime band nên
tùy"), but it must stay a recap and never read as the film re-posted. What
separates the two is not minutes. YouTube's reused-content policy allows
"edited footage ... with an added storyline and commentary" and refuses
clips "edited together with little or no narrative"; in KADOKAWA v. the
recap channels (N.D. Cal., order of 17 Jul 2026, on appeal) a video using
about 15% of one episode was still held to reproduce "significant portions"
because it only described and narrated. No number makes a recap safe. What
the pipeline CAN hold down are the three things a rights-holder or a
reviewer sees first:

  film shown     unique seconds of the source on screen / the film's length
                 (shipped: 7.1-21.5%)
  unnarrated     seconds of the video where the film plays with no narrator
                 (holds, breaths, film_speaks) / the video (shipped: 0-21.5%)
  longest raw    the longest run of film with no narrator in it (shipped:
                 0-28 s)
"""
from __future__ import annotations


def union_seconds(spans) -> float:
    """Seconds covered by [(a, b), ...] counting overlaps once."""
    tot, ca, cb = 0.0, None, None
    for a, b in sorted((float(a), float(b)) for a, b in spans if b > a):
        if cb is None or a > cb:
            if cb is not None:
                tot += cb - ca
            ca, cb = a, b
        else:
            cb = max(cb, b)
    if cb is not None:
        tot += cb - ca
    return tot


def unnarrated(lines) -> tuple:
    """(seconds of film with no narrator, longest such run in seconds),
    from the draft: holds and film_speaks units; consecutive ones join."""
    quiet = run = longest = 0.0
    for ln in lines or []:
        q = float(ln.get("narration_silence_seconds") or 0) + float(
            ln.get("film_speaks_seconds") or 0)
        if str(ln.get("narration") or "").strip():
            run = 0.0
            continue
        if q > 0:
            quiet += q
            run += q
            longest = max(longest, run)
    return quiet, longest


def measure(shown_spans, lines, film_sec: float, video_sec: float) -> dict:
    shown = union_seconds(shown_spans)
    quiet, longest = unnarrated(lines)
    return {"film shown (s)": round(shown, 1),
            "film shown (%)": round(100.0 * shown / film_sec, 1)
            if film_sec else None,
            "unnarrated (s)": round(quiet, 1),
            "unnarrated (%)": round(100.0 * quiet / video_sec, 1)
            if video_sec else None,
            "longest raw run (s)": round(longest, 1)}


def problems(m: dict, cfg) -> list:
    """What is over the bars, in words (empty = inside)."""
    out = []
    share = m.get("film shown (%)")
    smax = float(getattr(cfg, "RECAP_FILM_SHARE_MAX", 25.0))
    if share is not None and share > smax:
        out.append(f"{share:.1f}% of the film is on screen (bar {smax:.0f}%)"
                   f" - that much of the picture reads as the film, not a "
                   f"recap of it")
    un = m.get("unnarrated (%)")
    umax = float(getattr(cfg, "RECAP_UNNARRATED_SHARE_MAX", 15.0))
    if un is not None and un > umax:
        out.append(f"{un:.1f}% of the video is the film with no narrator "
                   f"(bar {umax:.0f}%) - fewer or shorter holds and "
                   f"film_speaks units")
    run = m.get("longest raw run (s)") or 0
    rmax = float(getattr(cfg, "RECAP_RAW_RUN_MAX_SEC", 30.0))
    if run > rmax:
        out.append(f"{run:.0f}s of the film run with no narrator (bar "
                   f"{rmax:.0f}s) - break it with a line")
    return out
