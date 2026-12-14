# -*- coding: utf-8 -*-
"""rights.py - what the channel knows about who owns a film and what they do
with a recap of it.

WHY. The channel's first uploads were claimed and got no views. A Content ID
claim is one of three policies the OWNER chose - Block, Monetize, Track - and
only Block takes the views away. YouTube publishes no per-owner numbers, so
the channel's own record is the only dataset that says which owners block.
Two files carry it:

  projects/<p>/rights.json   per film, written before any work: the lane,
                             the basis (public domain / permission / unknown),
                             the rights holders, the evidence
  <channel>/rights.jsonl     per Checks result, append-only, OUTSIDE the
                             repo (the repo is public; claimants and outcomes
                             are business data) - the same store as
                             pipeline/variation.py's history

and three uses read them:

  check()        before ingest: is this film in a dead lane, or owned by a
                 holder the ledger has seen block?
  where()        a claim's output segments -> the draft lines (or the intro)
                 that put that footage or sound on screen
  fix_plan()     what can be done about it: an AUDIO match on film sound is
                 muted at its lines (the film's track is the one thing in the
                 mix that is not licensed); a VIDEO Block is the film itself,
                 and the honest answer to a Block on many segments is a
                 different film - swapping in other shots of the same film
                 meets the same reference file

Nothing here hides footage from Content ID. Removing what was claimed is the
remedy YouTube itself offers (trim, mute); disguising it is not done.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path

import config

_CHANNEL_DIR = os.environ.get("CHANNEL_DIR") or str(
    Path(config.ROOT).parent / "channel")
LEDGER = Path(_CHANNEL_DIR) / "rights.jsonl"
LANES_FILE = Path(config.ROOT) / "config" / "lanes.json"

POLICIES = ("none", "block", "monetize", "track")
MATCHES = ("video", "audio", "both", "unknown")
STAGES = ("probe", "final", "published")
BASES = ("unknown", "public_domain", "permission", "licensed")

#: a claim segment and a line overlap when they share at least this much
#: (windows abut by a frame or two routinely; same bar as censor.py)
MIN_OVERLAP_SEC = 0.35

#: a Block on more than this many separate segments, or on more than this
#: share of the video, is the film, not a scene - fix_plan says so
BLOCK_SEGMENTS_FILM = int(config.RIGHTS_BLOCK_SEGMENTS_FILM)
BLOCK_SHARE_FILM = float(config.RIGHTS_BLOCK_SHARE_FILM)


# --------------------------------------------------------------------------- #
# time ranges as people type them from YouTube Studio
# --------------------------------------------------------------------------- #
def _secs(t: str) -> float:
    t = t.strip()
    if not t:
        raise ValueError("empty time")
    parts = t.split(":")
    if len(parts) > 3:
        raise ValueError(f"bad time {t!r}")
    v = 0.0
    for p in parts:
        if not re.fullmatch(r"\d+(\.\d+)?", p.strip()):
            raise ValueError(f"bad time {t!r}")
        v = v * 60 + float(p)
    return v


def parse_range(s: str) -> tuple[float, float]:
    """'3:10-3:42', '1:02:03-1:02:30', '190-222' -> (start, end) seconds."""
    m = re.fullmatch(r"\s*([\d:.]+)\s*[-–—]\s*([\d:.]+)\s*", str(s))
    if not m:
        raise ValueError(f"not a range: {s!r} (want e.g. 3:10-3:42)")
    a, b = _secs(m.group(1)), _secs(m.group(2))
    if b <= a:
        raise ValueError(f"range ends before it starts: {s!r}")
    return a, b


# --------------------------------------------------------------------------- #
# the ledger
# --------------------------------------------------------------------------- #
def record(project: str, claimant: str, policy: str, *, match: str = "unknown",
           regions=None, segments=None, stage: str = "probe",
           lane: str = "", film: str = "", note: str = "",
           when: str | None = None, ledger: Path | None = None) -> dict:
    """Append one Checks result. policy 'none' records a clean check - a
    clean result is data too (it is what makes a lane's block rate)."""
    policy = str(policy).lower()
    if policy not in POLICIES:
        raise ValueError(f"policy must be one of {POLICIES}")
    match = str(match).lower()
    if match not in MATCHES:
        raise ValueError(f"match must be one of {MATCHES}")
    if stage not in STAGES:
        raise ValueError(f"stage must be one of {STAGES}")
    if policy != "none" and not str(claimant).strip():
        raise ValueError("a claim needs its claimant (as Studio shows it)")
    if regions in (None, "", [], "worldwide"):
        regions = "worldwide"
    elif isinstance(regions, str):
        regions = [r.strip().upper() for r in regions.split(",") if r.strip()]
    rec = {"at": when or datetime.now().isoformat(timespec="seconds"),
           "project": project, "film": film, "lane": lane, "stage": stage,
           "claimant": str(claimant).strip(), "policy": policy,
           "match": match, "regions": regions,
           "segments": [[round(a, 2), round(b, 2)]
                        for a, b in (segments or [])],
           "note": note}
    led = Path(ledger or LEDGER)
    led.parent.mkdir(parents=True, exist_ok=True)
    with open(led, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def load(ledger: Path | None = None) -> list | None:
    """Every record, oldest first. None = no ledger yet (reported as such,
    never as 'no owner blocks')."""
    led = Path(ledger or LEDGER)
    if not led.exists():
        return None
    out = []
    for ln in led.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()


def holder_hits(holders: list, records: list) -> list:
    """Ledger records whose claimant is one of these holders: the words of
    one name are all among the words of the other ('Bigscreen Pictures' =
    'Bigscreen Pictures LLC'), case and punctuation ignored. Whole words,
    so a claimant 'SME' is not 'Smeagol Films'."""
    hs = [set(_norm(h).split()) for h in holders or [] if _norm(h)]
    out = []
    for r in records or []:
        c = set(_norm(r.get("claimant", "")).split())
        if c and any(h <= c or c <= h for h in hs):
            out.append(r)
    return out


def summary(records: list) -> dict:
    """Per claimant and per lane: how many results, how many Blocks."""
    by_claimant: dict = {}
    by_lane: dict = {}
    for r in records or []:
        pol = r.get("policy")
        if pol != "none":
            c = by_claimant.setdefault(r.get("claimant") or "?",
                                       {"claims": 0, "block": 0,
                                        "monetize": 0, "track": 0})
            c["claims"] += 1
            if pol in c:
                c[pol] += 1
        ln = by_lane.setdefault(r.get("lane") or "-",
                                {"projects": set(), "blocked": set()})
        ln["projects"].add(r.get("project"))
        if pol == "block":
            ln["blocked"].add(r.get("project"))
    lanes = {k: {"projects": len(v["projects"]),
                 "blocked": len(v["blocked"]),
                 "block_rate": round(len(v["blocked"]) /
                                     max(1, len(v["projects"])), 3)}
             for k, v in by_lane.items()}
    return {"claimants": by_claimant, "lanes": lanes}


# --------------------------------------------------------------------------- #
# per film: rights.json + lanes
# --------------------------------------------------------------------------- #
TEMPLATE = {
    "lane": "",
    "basis": "unknown",
    "holders": [],
    "evidence": "",
    "accept_risk": False,
    "watch_url": "",
    "_help": ("lane: one of config/lanes.json. basis: unknown | "
              "public_domain | permission | licensed. holders: the studio / "
              "distributor names (Wikipedia infobox 'Distributed by', and "
              "the Studio claimant name once known). evidence: for "
              "public_domain the reason and a link; for permission the "
              "email or contract. accept_risk: true only after reading why "
              "the check stopped. watch_url: the film's official release "
              "(it goes into description.txt)."),
}


def lanes() -> dict:
    try:
        return json.loads(LANES_FILE.read_text(encoding="utf-8"))["lanes"]
    except (OSError, ValueError, KeyError):
        return {}


def check(pdir: Path, records: list | None, lane_table: dict | None = None
          ) -> tuple[str, list]:
    """('OK' | 'STOP' | 'BAD', lines). STOP = a person decides (fill the
    file, or read the risk and set accept_risk). BAD = the file is wrong."""
    lane_table = lanes() if lane_table is None else lane_table
    rp = Path(pdir) / "rights.json"
    if not rp.exists():
        return "STOP", [f"{rp} did not exist - a template was written. Fill "
                        f"in lane, basis and holders (one minute, once per "
                        f"film), then run again."]
    try:
        r = json.loads(rp.read_text(encoding="utf-8-sig"))
    except ValueError as e:
        return "BAD", [f"rights.json is not valid JSON ({e})"]
    lane = str(r.get("lane") or "").strip()
    basis = str(r.get("basis") or "unknown").strip()
    holders = [h for h in (r.get("holders") or []) if str(h).strip()]
    accept = bool(r.get("accept_risk"))
    out: list = []
    if not lane:
        return "STOP", ["rights.json has no lane. Lanes: "
                        + ", ".join(sorted(lane_table)) + "."]
    if lane_table and lane not in lane_table:
        return "BAD", [f"lane {lane!r} is not in config/lanes.json ("
                       + ", ".join(sorted(lane_table)) + ")"]
    if basis not in BASES:
        return "BAD", [f"basis {basis!r} is not one of {BASES}"]
    info = lane_table.get(lane, {})
    risk = str(info.get("risk") or "unknown")
    out.append(f"lane {lane} (risk: {risk}) - {info.get('why', '')}".rstrip(" -"))
    stop = False
    if basis in ("public_domain", "permission", "licensed") \
            and not str(r.get("evidence") or "").strip():
        out.append(f"basis is {basis} but evidence is empty - write the "
                   f"reason and link (public domain) or the email/contract "
                   f"(permission). A dispute without it is a strike risk.")
        stop = True
    if not holders and basis == "unknown":
        out.append("holders is empty - name the distributor (Wikipedia "
                   "infobox) so the ledger can be matched.")
        stop = True
    if risk == "dead":
        out.append(f"lane {lane} is a DEAD lane: owners in it block or take "
                   f"recaps down. Choose another film, or set accept_risk "
                   f"after reading config/lanes.json.")
        stop = True
    if records is None:
        out.append("ledger: none yet (no Checks results recorded) - "
                   "tools/claims.py add after each Checks")
    else:
        hits = holder_hits(holders, records)
        blocks = [h for h in hits if h.get("policy") == "block"]
        if hits:
            out.append(f"ledger: {len(hits)} earlier result(s) from these "
                       f"holders, {len(blocks)} Block")
        if blocks:
            names = sorted({b.get("claimant", "?") for b in blocks})
            films = sorted({b.get("film") or b.get("project") for b in blocks})
            out.append(f"  {', '.join(names)} BLOCKED: {', '.join(films)}. "
                       f"The same owner is likely to block this film too.")
            stop = True
        lane_rate = summary(records)["lanes"].get(lane)
        if lane_rate:
            out.append(f"ledger: lane {lane}: {lane_rate['blocked']} of "
                       f"{lane_rate['projects']} film(s) blocked")
    if stop and not accept:
        return "STOP", out
    if stop and accept:
        out.append("accept_risk is set - continuing.")
    return "OK", out


# --------------------------------------------------------------------------- #
# a claim on the finished video -> lines
# --------------------------------------------------------------------------- #
def where(timeline: dict, segments: list) -> list:
    """For each (a, b) OUTPUT segment: {"segment", "intro": bool, "lines":
    [ids]} - the timeline lines whose output span overlaps it."""
    intro = float(timeline.get("intro_offset") or 0.0)
    rows = timeline.get("lines") or []
    out = []
    for a, b in segments:
        ids = []
        for t in rows:
            s, e = float(t.get("out_start", 0)), float(t.get("out_end", 0))
            if min(b, e) - max(a, s) >= MIN_OVERLAP_SEC:
                ids.append(t.get("id"))
        out.append({"segment": [a, b],
                    "intro": min(b, intro) - a >= MIN_OVERLAP_SEC,
                    "lines": ids})
    return out


def fix_plan(draft: dict, timeline: dict, claims: list) -> dict:
    """What to do about the claims on one render.

    audio_off      lines whose FILM sound is muted (film_audio: false):
                   audio or both matches that are not Track
    film_speaks    of those, <film_speaks> units: they play the film's
                   ORIGINAL mix, so a mute empties them - drop the unit
    video_lines    lines carrying claimed PICTURE under Block
    intro          a claimed segment reaches the intro montage
    verdict        'clean' | 'mute-film-audio' | 'rebind' | 'drop-film' |
                   'keep' (Monetize/Track only: the video stays up)
    """
    from pipeline import stems as _stems
    lines = {ln.get("id"): ln for ln in draft.get("lines") or []}
    # where the FILM's sound actually plays: the stem lines and the
    # film_speaks units (original mix). An audio match anywhere else is not
    # the film's track - it is the music, and muting the film fixes nothing.
    plays_film = set(_stems.film_audio_lines(draft)) | {
        i for i, ln in lines.items()
        if ln.get("film_speaks_seconds") is not None}
    total = float(timeline.get("total_duration") or 0.0) or 1.0
    music_suspect: set = set()
    audio_off: set = set()
    video_lines: set = set()
    intro_hit = False
    blocked_secs = 0.0
    blocked_segs = 0
    notes: list = []
    acting = [c for c in claims if c.get("policy") in ("block", "monetize")]
    for c in acting:
        segs = [tuple(s) for s in c.get("segments") or []]
        if not segs:
            notes.append(f"{c.get('claimant')}: no segments recorded - add "
                         f"them with --at (Studio > See details shows them)")
            continue
        hits = where(timeline, segs)
        m = c.get("match", "unknown")
        for h in hits:
            intro_hit = intro_hit or h["intro"]
            if m in ("audio", "both", "unknown"):
                film = [i for i in h["lines"] if i in plays_film]
                audio_off.update(film)
                if m == "audio" and not film and h["lines"]:
                    music_suspect.update(h["lines"])
            if m in ("video", "both", "unknown") and c.get("policy") == "block":
                video_lines.update(h["lines"])
        if c.get("policy") == "block" and m in ("video", "both", "unknown"):
            blocked_segs += len(segs)
            blocked_secs += sum(b - a for a, b in segs)
    fs = sorted(i for i in audio_off
                if lines.get(i, {}).get("film_speaks_seconds") is not None)
    if not acting:
        verdict = "clean" if not claims or all(
            c.get("policy") in ("none", "track") for c in claims) else "keep"
    elif blocked_segs > BLOCK_SEGMENTS_FILM or blocked_secs / total > BLOCK_SHARE_FILM:
        verdict = "drop-film"
    elif video_lines:
        verdict = "rebind"
    elif audio_off or fs:
        verdict = "mute-film-audio"
    elif music_suspect:
        verdict = "check-music"
    else:
        verdict = "keep"
    if music_suspect:
        notes.append(f"audio matched on line(s) "
                     f"{', '.join(str(i) for i in sorted(music_suspect))} "
                     f"where the film's sound is OFF - the match is the "
                     f"music bed or a cue: check that track's licence, or "
                     f"replace it")
    if all(c.get("policy") != "block" for c in acting) and acting:
        # Monetize: the video stays up; a mute only wins the revenue back
        notes.append("Monetize only: the video stays viewable; muting the "
                     "matched film audio may release the claim and return "
                     "the revenue")
    return {"verdict": verdict,
            "audio_off": sorted(i for i in audio_off if i is not None),
            "film_speaks": fs,
            "video_lines": sorted(i for i in video_lines if i is not None),
            "music_suspect": sorted(i for i in music_suspect if i is not None),
            "intro": intro_hit,
            "blocked_segments": blocked_segs,
            "blocked_share": round(blocked_secs / total, 3),
            "notes": notes}


def apply_audio_off(draft: dict, ids) -> int:
    """Set film_audio: false on these lines. Returns how many changed.
    stems.film_audio_lines() honours it - the one definition of where the
    film's own track plays."""
    n = 0
    want = set(ids)
    for ln in draft.get("lines") or []:
        if ln.get("id") in want and ln.get("film_audio") is not False:
            ln["film_audio"] = False
            n += 1
    return n
