# -*- coding: utf-8 -*-
"""
Music: one BED under the whole recap, with mood CUES layered on top.

Replaces the per-unit mood-bed switching (2c). The design, in one place:

  BED    projects/<name>/music/bed.mp3 - a single track looped seamlessly
         (crossfade at the loop point) under the ENTIRE recap, ducked ~-22 dB
         under narration and RAISED in holds.
  CUES   projects/<name>/music/cues/<mood>*.mp3 for tense/sad/action/mystery,
         1-3 files per mood, ROTATED so the same cue never repeats back to
         back. A cue is layered ON TOP of the bed and fires ONLY on a run of
         >=MUSIC_CUE_MIN_RUN consecutive lines of that mood, or a hold after a
         sad/reveal line - never on a single line. Fades in/out ~1.75s. While a
         cue plays the bed dips ~-6 dB; the cue itself ducks under narration
         like the bed (8-12 dB in action runs).
  REVEAL music/cues/reveal*.mp3 - bed and cues dip to near-silence 1-2s before
         a reveal line, one short sting lands on the reveal, then the bed
         returns.
  DENSITY about 1 cue / 90s on average at most, and >=20s between cues.
  ENDING music/ending.mp3 - ONE track for the close (the film's farewell
         song, a closing theme). It starts on a chosen line - music/ending.json
         {"from_line": N}, else the line right after the LAST <film_speaks>
         unit - and plays to the end: the bed fades out under it, no cue
         starts after it, it ducks under narration like a cue (a little
         louder: MUSIC_ENDING_DB) and swells in holds. Furious 7: "It's never
         goodbye." hands straight to the song, as in the film.

FALLBACKS, each printed:
  no cues          -> bed only
  no bed           -> music.mp3 (the legacy single track)
  neither          -> no music

This module PLANS (plan_music) and BUILDS ONE track file (build_music_track).
render.py then mixes that single pre-built track under the voice exactly as it
already mixes a bed, so the final filter graph stays one expression.
"""
from __future__ import annotations

import json
import os
import random
import subprocess
from pathlib import Path

from rich.console import Console

import config

console = Console()

_AUDIO_EXTS = (".mp3", ".m4a", ".wav", ".ogg")


def _lv_target() -> float:
    from pipeline import levels as _lv
    return round(float(_lv.music_target()), 1)


def _db(x: float) -> float:
    return 10.0 ** (float(x) / 20.0)


def _dur(ff: str, p: Path) -> float:
    r = subprocess.run(
        [config.ffprobe(), "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(p)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        return float((r.stdout or "0").strip())
    except ValueError:
        return 0.0


# --------------------------------------------------------------------------- #
# Discovery
# --------------------------------------------------------------------------- #
def bed_file(pdir: Path) -> Path | None:
    for ext in _AUDIO_EXTS:
        p = pdir / "music" / f"bed{ext}"
        if p.exists():
            return p
    return None


def plan_note(pdir: Path) -> tuple:
    """(level, text): what the render will do for music, said BEFORE it runs.

    It used to say "rendering VOICE-ONLY (no background music)" whenever the
    project's music/ folder was empty - but the render then picks the cues
    from the channel library itself (music_library.ensure_cues), so the line
    was wrong exactly when the library was going to do its job (Lost in the
    Stars). The bed is the owner's choice and is never picked."""
    import config as _c
    bed = bed_file(pdir) or legacy_music(pdir)
    cues = cue_files(pdir)
    auto = bool(getattr(_c, "MUSIC_LIBRARY_AUTO", True))
    if not cues and not auto and not bed and not ending_file(pdir):
        return ("warn", "No music: no bed, no cues, MUSIC_LIBRARY_AUTO off "
                        "- rendering VOICE-ONLY.")
    parts = [f"bed {bed.name}" if bed else
             f"NO BED - put your own at {Path(pdir).name}/music/bed.mp3 "
             f"(the library never picks a bed)",
             f"{sum(len(v) for v in cues.values())} cue(s) in music/cues"
             if cues else "cues picked from the channel library by the render"]
    return ("warn" if not bed else "info", "Music: " + "; ".join(parts) + ".")


def legacy_music(pdir: Path) -> Path | None:
    for ext in _AUDIO_EXTS:
        p = pdir / f"music{ext}"
        if p.exists():
            return p
    return None


def ending_file(pdir: Path) -> Path | None:
    for ext in _AUDIO_EXTS:
        p = pdir / "music" / f"ending{ext}"
        if p.exists():
            return p
    return None


def ending_start(pdir: Path, draft: dict, timeline: list):
    """(start seconds on the video timeline, line id, why) for the ending
    track, or None (said why). The line is music/ending.json's from_line,
    else the line after the last <film_speaks> unit in draft order."""
    lines = [l for l in draft.get("lines") or [] if isinstance(l, dict)]
    lid, why = None, ""
    cfg = pdir / "music" / "ending.json"
    if cfg.exists():
        try:
            lid = json.loads(cfg.read_text(encoding="utf-8-sig")).get(
                "from_line")
            why = "music/ending.json from_line"
        except (OSError, ValueError, AttributeError) as e:
            console.print(f"[red]Music: music/ending.json unreadable ({e}) - "
                          f"the ending track is NOT placed[/]")
            return None
    else:
        units = [i for i, l in enumerate(lines)
                 if l.get("film_speaks_seconds") is not None]
        if units and units[-1] + 1 < len(lines):
            lid = lines[units[-1] + 1].get("id")
            why = f"the line after the last film-speaks unit " \
                  f"(L{lines[units[-1]].get('id')})"
    if lid is None:
        console.print("[yellow]Music: music/ending.* is present but there is "
                      "no film-speaks unit to start after and no "
                      "music/ending.json {\"from_line\": N} - the ending track "
                      "is NOT placed[/]")
        return None
    slot = next((t for t in timeline if str(t.get("id")) == str(lid)), None)
    if slot is None or slot.get("start") is None:
        console.print(f"[red]Music: ending from line {lid} - that line is not "
                      f"on the timeline; the ending track is NOT placed[/]")
        return None
    return float(slot["start"]), lid, why


def cue_files(pdir: Path) -> dict[str, list[Path]]:
    """{mood: [files]} for every mood that has at least one cue, plus 'reveal'.

    Matched by filename PREFIX: tense*.mp3, sad*.mp3, action*.mp3, mystery*.mp3,
    reveal*.mp3 under music/cues/. Sorted so rotation is deterministic.
    """
    cdir = pdir / "music" / "cues"
    out: dict[str, list[Path]] = {}
    if not cdir.is_dir():
        return out
    moods = set(config.MUSIC_CUE_MOOD_FOR_TAG.values()) | {"reveal"}
    for mood in sorted(moods):
        hits = sorted(p for p in cdir.iterdir()
                      if p.suffix.lower() in _AUDIO_EXTS
                      and p.stem.lower().startswith(mood))
        if hits:
            out[mood] = hits
    return out


# --------------------------------------------------------------------------- #
# Planning
# --------------------------------------------------------------------------- #
def _mood_of(tag: str) -> str | None:
    return config.MUSIC_CUE_MOOD_FOR_TAG.get(str(tag or "").strip())


def cue_meta(cues: dict) -> dict:
    """{file name: description} from music/cues/cues.json beside the cue
    files (tools/music_library.py pick writes it), or {}."""
    for files in (cues or {}).values():
        for f in files:
            try:
                d = json.loads((Path(f).parent / "cues.json").read_text(
                    encoding="utf-8"))
                return d if isinstance(d, dict) else {}
            except (OSError, ValueError):
                return {}
    return {}


def scene_score(text: str, scenes: list) -> tuple:
    """(score, matched words): how many of a track's scene words the text
    uses. A word matches as a whole word or the start of one ("investigat"
    matches "investigates", "chase" matches "chased")."""
    import re
    t = " " + re.sub(r"[^a-z0-9' ]+", " ", str(text or "").lower()) + " "
    hits = []
    for w in scenes or []:
        w = str(w).lower().strip()
        if w and re.search(r"\b" + re.escape(w), t):
            hits.append(w)
    return len(hits), hits


def _entry_hold(run_start: float, run_end: float, holds: list):
    """Start of the hold a cue should enter in, or None: the first hold that
    ends at most MUSIC_CUE_HOLD_BEFORE_SEC before the run's first line, or
    starts within MUSIC_CUE_HOLD_REACH_SEC after it (and inside the run)."""
    before = float(getattr(config, "MUSIC_CUE_HOLD_BEFORE_SEC", 2.0))
    reach = float(getattr(config, "MUSIC_CUE_HOLD_REACH_SEC", 8.0))
    for hs, he in sorted((float(a), float(b)) for a, b in holds or []):
        if he <= hs:
            continue
        if run_start - before <= he and hs <= run_start + reach \
                and hs < run_end:
            return hs
    return None


def plan_cues(draft: dict, timeline: list, cues: dict,
              reveal_positions: list | None = None,
              hold_windows: list | None = None) -> list[dict]:
    """Decide WHERE cues play. Returns a list of
        {"mood", "file", "start", "end", "why"}
    ordered in time, honouring the min-run, rotation, and density rules.

    A cue is proposed by:
      - a RUN of >= MUSIC_CUE_MIN_RUN consecutive narrated lines sharing one cue
        mood (the cue spans the run), or
      - a HOLD that comes right after a sad or reveal line (the cue fills it).
    Then the density caps drop proposals that are too close together, and
    rotation picks which file so the same cue never repeats back to back.
    """
    reveal_positions = sorted(reveal_positions or [])
    hold_windows = hold_windows or []

    # line_id -> delivery tag, and id -> timeline slot
    tag_by_id = {l.get("id"): str(l.get("delivery") or "normal")
                 for l in draft.get("lines", [])}
    slot_by_id = {t.get("id"): t for t in timeline if t.get("id") is not None}
    # narrated lines in time order (those present in the timeline)
    ordered = [t for t in sorted(timeline, key=lambda t: t.get("start", 0.0))
               if t.get("id") in tag_by_id]

    proposals: list[dict] = []

    # 1. mood runs
    i = 0
    n = len(ordered)
    while i < n:
        mood = _mood_of(tag_by_id[ordered[i]["id"]])
        if mood is None or mood not in cues:
            i += 1
            continue
        j = i
        while j < n and _mood_of(tag_by_id[ordered[j]["id"]]) == mood:
            j += 1
        run = ordered[i:j]
        if len(run) >= config.MUSIC_CUE_MIN_RUN:
            rs, re_ = float(run[0]["start"]), float(run[-1]["end"])
            why = (f"run of {len(run)} {mood} lines "
                   f"(L{run[0]['id']}-L{run[-1]['id']})")
            # ENTER WHERE THE STORY ALREADY BREATHES (owner, 18 Nov). A cue
            # that starts under the narrator is heard as nothing; one that
            # starts in a hold is heard at once, then settles under the voice
            # when it comes back. Only a hold the story already has - right
            # before the run or early in it - so the entrance falls where the
            # film paused, never a pause made for the music.
            hs = _entry_hold(rs, re_, hold_windows)
            if hs is not None:
                why += f"; enters in the hold at {hs:.1f}s"
                rs = hs
            proposals.append({"mood": mood, "start": rs, "end": re_,
                              "why": why,
                              "ids": [t.get("id") for t in run]})
        i = j

    # 2. holds after a sad/reveal line -> a cue fills the hold
    for (hs, he) in hold_windows:
        # which narrated line ends just before this hold?
        prev = [t for t in ordered if t.get("end", 0.0) <= hs + 0.5]
        if not prev:
            continue
        ptag = tag_by_id[prev[-1]["id"]]
        if ptag == "sad" and "sad" in cues:
            proposals.append({"mood": "sad", "start": float(hs),
                              "end": float(he),
                              "why": f"hold after a sad line (L{prev[-1]['id']})",
                              "ids": [prev[-1]["id"]]})
        elif ptag == "reveal" and "sad" in cues:
            # after a reveal, a sad/soft cue lets it settle
            proposals.append({"mood": "sad", "start": float(hs),
                              "end": float(he),
                              "why": f"hold after a reveal (L{prev[-1]['id']})",
                              "ids": [prev[-1]["id"]]})

    proposals.sort(key=lambda p: p["start"])

    # 3. density caps: >= MIN_GAP between cues, and <= 1 per AVG_SPACING on
    # average across the film.
    total = ordered[-1]["end"] if ordered else 0.0
    cap_by_avg = int(total / config.MUSIC_CUE_AVG_SPACING_SEC) + 1
    kept: list[dict] = []
    last_end = -1e9
    for p in proposals:
        if p["start"] < last_end + config.MUSIC_CUE_MIN_GAP_SEC:
            continue
        kept.append(p)
        last_end = p["end"]
    if len(kept) > cap_by_avg:
        # keep the LONGEST runs (most earned), preserving time order after
        kept = sorted(sorted(kept, key=lambda p: p["end"] - p["start"],
                             reverse=True)[:cap_by_avg],
                      key=lambda p: p["start"])

    # 4. WHICH track. With the library's descriptions (music/cues/cues.json,
    # written by tools/music_library.py pick), each placement gets the track
    # whose scene words its own lines use most (owner, 18 Nov: "có cả phần
    # miêu tả ... để biết chỗ nào phù hợp"): a chase gets the chase cue, a
    # death the death cue. Fewest uses in this film breaks a tie, and the same
    # file never plays twice in a row. Without descriptions: plain rotation.
    text_by_id = {l.get("id"): str(l.get("narration") or "")
                  for l in draft.get("lines", [])}
    meta = cue_meta(cues)
    if meta:
        uses: dict[str, int] = {}
        last: dict[str, Path] = {}
        for p in kept:
            files = list(cues[p["mood"]])
            text = " ".join(text_by_id.get(i, "") for i in p.get("ids", []))

            def rank(f, _t=text):
                m = meta.get(f.name) or {}
                sc, hits = scene_score(_t, m.get("scenes") or [])
                return (-sc, uses.get(f.name, 0), files.index(f)), hits
            ranked = sorted(files, key=lambda f: rank(f)[0])
            if len(ranked) > 1 and last.get(p["mood"]) == ranked[0]:
                ranked = ranked[1:] + ranked[:1]
            f = ranked[0]
            hits = rank(f)[1]
            uses[f.name] = uses.get(f.name, 0) + 1
            last[p["mood"]] = f
            p["file"] = f
            title = (meta.get(f.name) or {}).get("title", f.name)
            p["why"] += (f"; {title} - its scenes match "
                         f"{', '.join(hits[:4])}" if hits else
                         f"; {title} - no scene word matched, least used")
        return kept

    rot: dict[str, int] = {}
    last_file_for_mood: dict[str, Path] = {}
    for p in kept:
        files = cues[p["mood"]]
        idx = rot.get(p["mood"], 0) % len(files)
        f = files[idx]
        if len(files) > 1 and last_file_for_mood.get(p["mood"]) == f:
            idx = (idx + 1) % len(files)
            f = files[idx]
        rot[p["mood"]] = idx + 1
        last_file_for_mood[p["mood"]] = f
        p["file"] = f
    return kept


# --------------------------------------------------------------------------- #
# Where in its track a cue starts: the BEST stretch (owner, 18 Nov)
# --------------------------------------------------------------------------- #
def _envelope(ff: str, src: Path, sr: int = 11025):
    """(50 ms frame energies in dB, seconds) of `src`, mono, or None."""
    import numpy as np
    r = subprocess.run([ff, "-v", "error", "-i", str(src), "-ac", "1", "-ar",
                        str(sr), "-f", "s16le", "-"], capture_output=True)
    if r.returncode != 0 or not r.stdout:
        return None
    x = np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    fr = int(sr * 0.05)
    nf = len(x) // fr
    if nf < 40:
        return None
    e = (x[:nf * fr].reshape(nf, fr) ** 2).mean(axis=1) + 1e-12
    return 10.0 * np.log10(e), len(x) / sr


def best_start(env_db, dur: float, need: float = 0.0) -> tuple:
    """(seconds, why): where in the track a cue of `need` seconds should
    start - its BEST stretch, not its first one (owner, 18 Nov: "phải ở
    khúc mà nhạc hay ... lúc nào cũng bắt đầu từ khúc đầu thì hên xui").

    A cue plays 10-25 seconds of a 2-6 minute piece. From 0 s that is the
    part of the song written to lead INTO it - on the Furious 7 cue files
    the first 4 s sit 2.3-5.6 dB under the track as a whole - and under the
    narrator it was heard as nothing.

    Every window of `need` seconds (20 when unknown) is scored by its
    loudness, less half its spread: the fullest stretch that stays full,
    which in cinematic writing is where the piece has arrived - the theme
    stated with everything playing, the build, the hit - rather than one
    loud hit inside a quiet passage. The start is then moved to the
    strongest rise within 1.5 s, so the cue begins on a note (a phrase or a
    bar starting), not in the middle of one.
    """
    import numpy as np
    e = np.asarray(env_db, dtype=float)
    nsec = len(e) // 20
    win = int(max(4, round(need or 20.0)))
    if nsec <= win + 1:
        return 0.0, f"the track ({dur:.0f}s) is no longer than the cue"
    lin = 10.0 ** (e[:nsec * 20] / 10.0)
    sec = 10.0 * np.log10(lin.reshape(nsec, 20).mean(axis=1))
    best, s_best = -1e9, 0
    for st in range(0, nsec - win + 1):
        w = sec[st:st + win]
        score = (10.0 * np.log10((10.0 ** (w / 10.0)).mean())
                 - 0.5 * float(w.std()))
        if score > best + 1e-9:
            best, s_best = score, st
    lo = max(3, s_best * 20 - 30)
    hi = min(len(e) - 1, s_best * 20 + 30, (nsec - win) * 20)
    at, rise_best = s_best * 20, -1e9
    for k in range(lo, max(lo + 1, hi)):
        rise = e[k] - max(e[k - 3:k])
        if rise > rise_best:
            rise_best, at = rise, k
    t = max(0.0, at * 0.05 - 0.05)
    if t + need > dur:
        t = max(0.0, dur - need)
    head = 10.0 * np.log10((10.0 ** (sec[:win] / 10.0)).mean())
    return round(t, 2), (f"best {win}s stretch starts at {t:.1f}s "
                         f"({best + 0.0:.1f} dB score; the first {win}s "
                         f"would be {head:.1f} dB)")


def cue_entry(ff: str, pdir: Path, src: Path, need: float = 0.0) -> float:
    """Seconds into `src` at which a cue of `need` seconds starts.

    music/cue_starts.json {"<file name>": seconds} wins (a start the owner
    chose by ear, or the library's); else best_start() on the file's own
    envelope, cached next to the normalised files.
    MUSIC_CUE_FROM_ARRIVAL False -> 0 (the old behaviour)."""
    if not getattr(config, "MUSIC_CUE_FROM_ARRIVAL", True):
        return 0.0
    try:
        chosen = json.loads((pdir / "music" / "cue_starts.json").read_text(
            encoding="utf-8"))
        if src.name in chosen:
            return max(0.0, float(chosen[src.name]))
    except (OSError, ValueError, TypeError):
        pass
    try:
        stt = src.stat()
    except OSError:
        return 0.0
    cache = pdir / "music" / "_norm" / "_envelopes.json"
    key = f"{src.name}:{stt.st_size}:{int(stt.st_mtime)}"
    try:
        store = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        store = {}
    hit = store.get(key)
    if not isinstance(hit, dict):
        got = _envelope(ff, src)
        if got is None:
            return 0.0
        env, dur = got
        hit = {"dur": round(dur, 2), "env": [round(float(v), 1) for v in env]}
        store[key] = hit
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(store), encoding="utf-8")
        except OSError:
            pass
    t, why = best_start(hit["env"], float(hit["dur"]), need)
    console.print(f"[dim]  music: {src.name} - {why}[/]")
    return t


# --------------------------------------------------------------------------- #
# Building the one track
# --------------------------------------------------------------------------- #
def bed_silences(ff: str, src: Path, min_sec: float | None = None,
                 floor_db: float | None = None) -> list:
    """[(start, end)] stretches of silence in `src` at least min_sec long."""
    import re as _re
    min_sec = float(min_sec if min_sec is not None else
                    getattr(config, "MUSIC_BED_MAX_SILENCE_SEC", 3.0))
    floor_db = float(floor_db if floor_db is not None else
                     getattr(config, "MUSIC_BED_SILENCE_DB", -60.0))
    try:
        r = subprocess.run([ff, "-hide_banner", "-nostats", "-i", str(src),
                            "-af", f"silencedetect=n={floor_db}dB:d={min_sec}",
                            "-f", "null", "-"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
    except OSError as e:
        # cannot look: loop the bed as it is (the old behaviour), never stop
        # the render over it
        console.print(f"[yellow]Music: could not scan {Path(src).name} for "
                      f"silence ({e}); looping it as it is.[/]")
        return []
    log = r.stderr or ""
    starts = [float(x) for x in _re.findall(r"silence_start:\s*([-\d.]+)", log)]
    ends = [float(x) for x in _re.findall(r"silence_end:\s*([-\d.]+)", log)]
    out = []
    for i, a in enumerate(starts):
        b = ends[i] if i < len(ends) else None
        if b is None:                  # silent to the end of the file
            b = _duration(ff, src) or a
        out.append((max(0.0, a), b))
    return out


def _duration(ff: str, src: Path) -> float | None:
    try:
        r = subprocess.run([config.ffprobe(), "-v", "error", "-show_entries",
                            "format=duration", "-of", "csv=p=0", str(src)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        return float(r.stdout.strip())
    except Exception:
        return None


def playable_bed(ff: str, pdir: Path, src: Path | None) -> Path | None:
    """The owner's bed with its long silences taken out, so the loop is music.

    The bed is looped under the whole video. Lost in the Stars' bed.mp3 was
    16:00 long but held music only for its first 5:35 - the rest was digital
    silence (-91 dB) - so the 20-minute video had a bed from 0:00-5:35, NONE
    from 5:35 to 16:00, and the bed again when the file looped. A silence
    longer than MUSIC_BED_MAX_SILENCE_SEC is not part of a bed; it is cut,
    keeping a short tail so the music's own decay is not clipped. The owner's
    file is never changed and nothing is picked for them: the cut copy is
    cached in music/_norm/, and the render says what it skipped.
    """
    if src is None:
        return None
    src = Path(src)
    sil = bed_silences(ff, src)
    if not sil:
        return src
    keep_tail = 0.5
    cuts = [(a + keep_tail, b) for a, b in sil if b - a > keep_tail + 0.05]
    if not cuts:
        return src
    try:
        stt = src.stat()
        key = f"playable:{src.name}:{stt.st_size}:{int(stt.st_mtime)}"
    except OSError:
        return src
    import hashlib
    h = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
    ndir = pdir / "music" / "_norm"
    ndir.mkdir(parents=True, exist_ok=True)
    outp = ndir / f"bed_{h}.wav"
    total = _duration(ff, src) or 0.0
    cut_sec = sum(b - a for a, b in cuts)
    music_sec = max(0.0, total - cut_sec)

    def _mmss(x):
        return f"{int(x // 60)}:{int(x % 60):02d}"
    where = ", ".join(f"{_mmss(a)}-{_mmss(b)}" for a, b in sil)
    if music_sec < 5.0:
        console.print(f"[yellow]Music: {src.name} is silent ({where}) - "
                      f"rendering with no bed under the voice.[/]")
        return None
    if not outp.exists():
        expr = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in cuts)
        r = subprocess.run(
            [ff, "-y", "-v", "error", "-i", str(src), "-af",
             f"aselect='not({expr})',asetpts=N/SR/TB,"
             f"aformat=sample_rates=48000:channel_layouts=stereo",
             "-c:a", "pcm_s16le", str(outp)], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0 or not outp.exists():
            console.print(f"[yellow]Music: could not cut the silence out of "
                          f"{src.name} ({where}); looping it as it is.[/]")
            return src
    console.print(f"[yellow]Music: {src.name} has {cut_sec:.0f}s of silence "
                  f"({where}) - skipped, so the bed loops its "
                  f"{_mmss(music_sec)} of music instead of going quiet.[/]")
    return outp


def normalized(ff: str, pdir: Path, src: Path,
               target: float | None = None) -> Path:
    """`src` loudness-normalised to a common level, cached. Returns a path.

    Measures integrated loudness with ebur128 and applies the difference as a
    STATIC gain. Deliberately not two-pass `loudnorm`: its dynamic mode
    compresses, which would flatten exactly the dynamics a cue depends on to
    land as an event rather than as more bed.

    Why this exists: the gains the mix is built on (-12 dB for a cue, -8 for an
    action cue, -2 in a hold) are SMALLER than the loudness spread of the
    files they are applied to - 9.0 dB across this project's five cues. So
    "+10 dB above the bed" was a different instruction for every cue, and the
    quiet ones never rose out of it. Normalising first is what makes a gain
    mean something.
    """
    if not getattr(config, "MUSIC_NORMALIZE", True):
        return src
    if target is None:
        # MUSIC_NORMALIZE_LUFS, or the narrator's measured loudness when
        # MUSIC_NORMALIZE_TO_VOICE is on (pipeline/levels.py)
        from pipeline import levels as _lv
        target = _lv.music_target()
    target = round(float(target), 1)
    try:
        stt = src.stat()
        key = f"{src.name}:{stt.st_size}:{int(stt.st_mtime)}:{target:.1f}"
    except OSError:
        return src
    import hashlib
    h = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
    ndir = pdir / "music" / "_norm"
    ndir.mkdir(parents=True, exist_ok=True)
    outp = ndir / f"{h}.wav"
    meta = ndir / f"{h}.json"
    if outp.exists() and meta.exists():
        return outp

    from pipeline import audio_check as _ac
    measured = _ac.integrated(src)
    if measured is None:
        console.print(f"[yellow]Music:[/] could not measure {src.name}'s "
                      f"loudness; using it unnormalised.")
        return src
    gain = target - float(measured)
    r = subprocess.run(
        [ff, "-y", "-v", "error", "-i", str(src),
         "-af", (f"volume={gain:+.2f}dB,"
                 f"aformat=sample_rates=48000:channel_layouts=stereo"),
         "-c:a", "pcm_s16le", str(outp)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0 or not outp.exists():
        console.print(f"[yellow]Music:[/] normalising {src.name} failed; "
                      f"using it as-is.")
        return src
    meta.write_text(json.dumps({"src": src.name, "measured_lufs": measured,
                                "target_lufs": target,
                                "gain_db": round(gain, 2)}),
                    encoding="utf-8")
    console.print(f"[dim]  music: {src.name} {measured:+.1f} -> "
                  f"{target:+.1f} LUFS ({gain:+.1f} dB)[/]")
    return outp


def cue_fades(length: float, fade: float) -> tuple:
    """(fade-in length, fade-out start, fade-out length) for a cue of
    `length` seconds. Each fade is at most half the cue, and the fade-out
    ENDS at the cue's end.

    The fade-out used to start at length - fade with the FULL fade while its
    length was capped at length/2: a 2.0 s cue (a hold after a sad line)
    faded out from 0.25 s to 1.25 s, over its own fade-in, and was silent
    for its last 0.75 s. Lost in the Stars' three hold cues peaked for a
    moment and measured -0.8 to +7.7 dB on the music track against +9 to
    +13 for every longer cue."""
    f = max(0.0, min(float(fade), float(length) / 2.0))
    return round(f, 3), round(max(0.0, float(length) - f), 3), round(f, 3)


def build_music_track(ff: str, pdir: Path, out: Path, total_dur: float,
                      bed: Path | None, cue_plan: list[dict],
                      reveal_positions: list | None = None,
                      hold_windows: list | None = None,
                      film_speaks_windows: list | None = None,
                      ending: dict | None = None) -> bool:
    """Render the bed (looped, crossfaded at the loop point) with the cues
    layered on top and the reveal dips, to one wav of length total_dur.

    This bed+cues track still has NO narration in it and is NOT ducked -
    render.py sidechains it under the voice afterwards, exactly as it does a
    mood bed. What IS baked here is every RELATIONSHIP that must survive that
    single global duck: the per-cue bed dip, the reveal near-silence dip, and
    each cue's level relative to the bed (see the cue loop below - this is what
    makes a cue audible rather than another layer of bed).
    """
    reveal_positions = sorted(reveal_positions or [])
    hold_windows = hold_windows or []
    film_speaks_windows = film_speaks_windows or []
    fade = config.MUSIC_CUE_FADE_SEC
    dip = config.MUSIC_PRE_REVEAL_DROP_SEC
    near = config.MUSIC_PRE_REVEAL_LEVEL
    bed_dip = _db(config.MUSIC_CUE_BED_DIP_DB)

    # EVERY source normalised to one loudness before any gain is applied.
    if bed is not None:
        bed = normalized(ff, pdir, Path(bed))
        inputs = ["-stream_loop", "-1", "-t", f"{total_dur:.3f}",
                  "-i", str(bed)]
    else:                       # an ending track with no bed: silence under it
        inputs = ["-f", "lavfi", "-t", f"{total_dur:.3f}",
                  "-i", "anullsrc=r=48000:cl=stereo"]

    # bed volume expression: 1.0 normally, dip to bed_dip while a cue plays,
    # dip to `near` for `dip` seconds before each reveal.
    bed_terms = []
    for p in cue_plan:
        bed_terms.append(f"between(t,{p['start']:.3f},{p['end']:.3f})*{bed_dip:.4f}")
    bed_vol = "1"
    if bed_terms:
        # max of (1 outside cues) and the dip inside cues: use a product form
        # - simplest correct: start at 1, multiply by bed_dip inside each cue.
        inside = "+".join(f"between(t,{p['start']:.3f},{p['end']:.3f})"
                          for p in cue_plan)
        bed_vol = f"if(gt({inside},0),{bed_dip:.4f},1)"
    # reveal near-silence wins over everything
    for rp in reveal_positions:
        lo = max(0.0, rp - dip)
        bed_vol = f"if(between(t,{lo:.3f},{rp:.3f}),{near:.4f},{bed_vol})"

    # ...and a <film_speaks> unit wins over THAT. The film is talking; the bed
    # gets out of the way. Faded in and out over FILM_SPEAKS_MUSIC_FADE_SEC so
    # the moment is lowered into and lifted out of, not cut out - a hard edge
    # here reads as the audio breaking.
    _fs_lvl = _db(float(getattr(config, "FILM_SPEAKS_MUSIC_DB", -20.0)))
    _fs_fade = max(0.05, float(getattr(config, "FILM_SPEAKS_MUSIC_FADE_SEC",
                                       0.75)))
    for (fa, fb) in film_speaks_windows:
        fa, fb = float(fa), float(fb)
        if fb <= fa:
            continue
        # a trapezoid that goes DOWN to _fs_lvl, including the fade either
        # side of the unit itself
        ra, rb = max(0.0, fa - _fs_fade), fb + _fs_fade
        ramp = (f"min(clip((t-{ra:.3f})/{_fs_fade:.3f},0,1),"
                f"clip(({rb:.3f}-t)/{_fs_fade:.3f},0,1))")
        bed_vol = (f"if(between(t,{ra:.3f},{rb:.3f}),"
                   f"({bed_vol})*(1-(1-{_fs_lvl:.5f})*{ramp}),{bed_vol})")

    # the ENDING takes over: the bed fades out across the seconds before it
    if ending:
        _es = float(ending["start"])
        _ef = max(0.1, float(getattr(config, "MUSIC_ENDING_BED_FADE_SEC", 2.0)))
        bed_vol = f"({bed_vol})*clip(({_es:.3f}-t)/{_ef:.3f},0,1)"

    parts = [f"[0:a]aformat=sample_rates=48000:channel_layouts=stereo,"
             f"volume='{bed_vol}':eval=frame[bed]"]
    labels = ["[bed]"]
    idx = 1

    # each cue: an input trimmed to its length, faded, placed at its start
    #
    # THE CUE LEVEL, and why it has to be baked in here.
    # render.py mixes this finished track under the voice with ONE duck
    # (MUSIC_DUCK_DB, -22 dB) applied to the whole thing. So a cue inside this
    # track was ducked to exactly the same depth as the bed - the event sat at
    # the level of the furniture it was supposed to rise above. That is why the
    # cues could not be heard, and MUSIC_CUE_DUCK_DB / _ACTION_DB were DEAD
    # CONFIG: nothing anywhere read them.
    #
    # The mix architecture does not need changing to fix it. Give each cue a
    # RELATIVE gain of (cue duck - bed duck) here, and the single global duck
    # then lands the bed at MUSIC_DUCK_DB and the cue at MUSIC_CUE_DUCK_DB:
    #     bed  -22 dB          cue  -22 + 10 = -12 dB
    #     action cue           -22 + 14 =  -8 dB
    # It falls out correctly in holds too: the silence swell raises the whole
    # track to SILENCE_MUSIC_VOLUME (0.30, -10.5 dB), which puts a cue at
    # -0.5 dB - near full level, which is what a hold is for.
    _bed_duck = float(getattr(config, "MUSIC_DUCK_DB", -22.0))
    _cue_duck = float(getattr(config, "MUSIC_CUE_DUCK_DB", -12.0))
    _cue_duck_action = float(getattr(config, "MUSIC_CUE_DUCK_ACTION_DB", -8.0))
    for k, p in enumerate(cue_plan):
        cue_len = p["end"] - p["start"]
        if cue_len < 1.0:
            continue
        # normalised, like the bed - this is the whole point of item 5. The
        # cue files here span 9.0 dB of integrated loudness, which is more
        # than the gain differences below, so without this the +10 dB lift
        # landed anywhere from +2 to +17 dB in practice.
        inputs += ["-i", str(normalized(ff, pdir, Path(p["file"])))]
        # play from where the music has ARRIVED, not from its soft opening
        _from = cue_entry(ff, pdir, Path(p["file"]), need=cue_len)
        p["from"] = _from
        delay_ms = int(max(0.0, p["start"]) * 1000)
        lbl = f"cue{k}"
        _target = (_cue_duck_action if str(p.get("mood")) == "action"
                   else _cue_duck)
        _rel = _target - _bed_duck          # dB, positive = louder than bed
        # A cue overlapping a <film_speaks> unit must duck with the bed. It is
        # the louder of the two by design (MUSIC_CUE_HOLD_DB puts it near full
        # level in a hold), so leaving it out of the duck would leave exactly
        # the layer that was drowning the dialogue.
        _cvol = f"volume={_rel:+.2f}dB"
        for (fa, fb) in film_speaks_windows:
            fa, fb = float(fa), float(fb)
            if fb <= fa or fb <= p["start"] or fa >= p["end"]:
                continue
            ra, rb = max(0.0, fa - _fs_fade), fb + _fs_fade
            # relative to the CUE's own clock, which starts at p['start']
            la, lb = ra - p["start"], rb - p["start"]
            ramp = (f"min(clip((t-{la:.3f})/{_fs_fade:.3f}\\,0\\,1)\\,"
                    f"clip(({lb:.3f}-t)/{_fs_fade:.3f}\\,0\\,1))")
            _cvol = (f"volume='if(between(t\\,{la:.3f}\\,{lb:.3f})\\,"
                     f"{_db(_rel):.5f}*(1-(1-{_fs_lvl:.5f})*{ramp})\\,"
                     f"{_db(_rel):.5f})':eval=frame")
            break
        # fade in/out within the cue, lift to its level, delay to its start,
        # pad to full length
        _fin, _fst, _fout = cue_fades(cue_len, fade)
        parts.append(
            f"[{idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,"
            f"atrim=start={_from:.3f}:duration={cue_len:.3f},"
            f"asetpts=PTS-STARTPTS,"
            f"afade=t=in:st=0:d={_fin:.2f},"
            f"afade=t=out:st={_fst:.2f}:d={_fout:.2f},"
            f"{_cvol},"
            f"adelay={delay_ms}|{delay_ms},apad=whole_dur={total_dur:.3f}[{lbl}]")
        labels.append(f"[{lbl}]")
        idx += 1

    if ending:
        _es = float(ending["start"])
        _elen = max(0.0, total_dur - _es)
        if _elen >= 1.0:
            inputs += ["-i", str(normalized(ff, pdir, Path(ending["file"])))]
            _rel = float(getattr(config, "MUSIC_ENDING_DB", -10.0)) - _bed_duck
            _fin = min(float(getattr(config, "MUSIC_ENDING_FADE_IN_SEC", 1.0)),
                       _elen / 2)
            _fout = min(float(getattr(config, "MUSIC_ENDING_FADE_OUT_SEC",
                                      3.0)), _elen / 2)
            _dms = int(_es * 1000)
            parts.append(
                f"[{idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,"
                f"atrim=duration={_elen:.3f},"
                f"afade=t=in:st=0:d={_fin:.2f},"
                f"afade=t=out:st={max(0.0, _elen - _fout):.2f}:d={_fout:.2f},"
                f"volume={_rel:+.2f}dB,"
                f"adelay={_dms}|{_dms},apad=whole_dur={total_dur:.3f}[ending]")
            labels.append("[ending]")
            idx += 1

    if len(labels) == 1:
        # bed only (no cues placed) - still render the bed track so the caller
        # has a single file with the reveal dips baked in.
        graph = parts[0].replace("[bed]", "[mixout]")
    else:
        graph = ";".join(parts) + ";" + "".join(labels) + \
            f"amix=inputs={len(labels)}:duration=first:normalize=0," \
            f"alimiter=limit=0.95[mixout]"

    # Record WHAT WAS PLACED, so the post-render check can measure the
    # finished mix at those exact timestamps instead of guessing where a cue
    # was meant to be. Written next to the track; harmless to keep.
    try:
        # WRITTEN TO THE PROJECT DIR, NOT _work. It used to go next to the
        # track in _work/, which render.py DELETES (rmtree) before the
        # post-render checks run - so [MUSIC-CUE] and [FILM-SPEAKS] read a
        # file that had just been removed and reported SKIPPED on every
        # render that did not pass --keep-temp. A gate that is green because
        # its input is missing is worse than no gate.
        _plan_tmp = pdir / "music_plan.json.tmp"
        _plan_tmp.write_text(json.dumps({
            "cues": [{"at": p["start"], "dur": p["end"] - p["start"],
                      "mood": p.get("mood"),
                      "file": Path(p["file"]).name} for p in cue_plan],
            "film_speaks": [[float(a), float(b)]
                            for a, b in film_speaks_windows],
            "ending": ({"at": float(ending["start"]),
                        "file": Path(ending["file"]).name,
                        "line": ending.get("line")} if ending else None),
            "holds": [[float(a), float(b)] for a, b in hold_windows],
            "normalize_lufs": (_lv_target()
                               if getattr(config, "MUSIC_NORMALIZE", True)
                               else None),
        }, indent=1), encoding="utf-8")
        os.replace(_plan_tmp, pdir / "music_plan.json")
    except OSError as e:
        # Silently passing here left the PREVIOUS render's plan on disk, and
        # the post-render [MUSIC-CUE] check then measured this mix at another
        # cut's cue positions. Remove the stale plan so the check reports the
        # plan as missing (a pipeline fault) instead of measuring wrong spots.
        msg = (f"Music: could not write music_plan.json ({e}) - the "
               f"post-render cue check has no cue positions for this mix")
        for _stale in (pdir / "music_plan.json", pdir / "music_plan.json.tmp"):
            try:
                _stale.unlink()
            except FileNotFoundError:
                pass
            except OSError as _ue:
                msg += (f"; {_stale.name} could NOT be removed ({_ue}) and "
                        f"describes an EARLIER mix")
        console.print(f"[red]{msg}[/]")

    cmd = [ff, "-y", *inputs, "-filter_complex", graph,
           "-map", "[mixout]", "-t", f"{total_dur:.3f}",
           "-c:a", "pcm_s16le", str(out)]
    from pipeline.ffcmd import fit
    r = subprocess.run(fit(cmd), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0 or not out.exists():
        console.print("[yellow]Music:[/] bed+cues build failed; "
                      "falling back to the plain bed.")
        console.print((r.stderr or "")[-400:])
        return False
    return True


# --------------------------------------------------------------------------- #
# Top-level: decide what track render.py should mix
# --------------------------------------------------------------------------- #
def resolve_music(ff: str, pdir: Path, work: Path, draft: dict, timeline: list,
                  total_dur: float, reveal_positions: list | None = None,
                  hold_windows: list | None = None,
                  legacy: Path | None = None,
                  film_speaks_windows: list | None = None):
    """Return (track_path, is_prebuilt, note) for render.py to mix, applying the
    fallback ladder and PRINTING which design is active and which files it found.

      bed + cues  -> prebuilt bed+cues track           (is_prebuilt True)
      bed only    -> the bed, looped by render.py      (is_prebuilt False)
      music.mp3   -> the legacy single track           (is_prebuilt False)
      neither     -> (None, ...) : render with no music

    PRECEDENCE: projects/<name>/music/ always wins over the legacy single track
    that recap.py auto-discovers (or --music downloads) and passes as `legacy`.
    If music/bed.* is absent but CUES exist, the legacy track is promoted to BE
    the bed so the cues still layer - dropping to "legacy single track" there
    silently threw away a populated music/cues/ directory.
    """
    bed = playable_bed(ff, pdir, bed_file(pdir))
    cues = cue_files(pdir)
    # reveal stings live under 'reveal'; mood cues are the rest
    mood_cues = {m: f for m, f in cues.items() if m != "reveal"}
    if legacy is None:
        legacy = legacy_music(pdir)

    # ---- say what was FOUND, before saying what will be used ---------------
    _found = []
    _found.append(f"music/bed{bed.suffix}" if bed else "no music/bed.*")
    if cues:
        _found.append("music/cues: " + ", ".join(
            f"{m} x{len(f)}" for m, f in sorted(cues.items())))
    else:
        _found.append("no music/cues/*")
    _found.append(f"legacy {legacy.name}" if legacy else "no legacy music.*")
    console.print(f"[dim]Music files: {' | '.join(_found)}[/]")

    # ---- the ENDING track (music/ending.*) -------------------------------
    ending = None
    _ef = ending_file(pdir)
    if _ef is not None and not getattr(config, "MUSIC_ENDING_ENABLE", False):
        # owner, 18 Nov: "k cần nhạc kết trong vid luôn" - the bed (and its
        # holds) carries the close. The file is left where it is.
        console.print(f"[dim]Music: {_ef.name} present but the ending track "
                      f"is OFF (MUSIC_ENDING_ENABLE) - the bed runs to the "
                      f"end[/]")
        _ef = None
    if _ef is not None:
        _st = ending_start(pdir, draft, timeline)
        if _st is not None:
            ending = {"file": _ef, "start": _st[0], "line": _st[1]}
            console.print(f"[cyan]Music: ENDING[/] {_ef.name} from line "
                          f"{_st[1]} ({_st[2]}) at {_st[0]:.1f}s to the end; "
                          f"the bed fades out under it, no cue after it")

    bed_is_legacy = False
    if bed is None and legacy is not None and ending is not None:
        bed, bed_is_legacy = legacy, True
    if bed is None and ending is not None:
        out = work / "music_track.wav"
        if build_music_track(ff, pdir, out, total_dur, None, [],
                             reveal_positions, hold_windows,
                             film_speaks_windows=film_speaks_windows,
                             ending=ending):
            console.print("[cyan]Music design: ENDING ONLY[/] - no bed, no "
                          "cues; silence until the ending track")
            return out, True, "ending only"
        return None, False, "no music (ending build failed)"
    if bed is None:
        if legacy is not None and mood_cues:
            # promote the legacy track to bed so the cues are not thrown away
            bed, bed_is_legacy = legacy, True
            console.print(
                f"[cyan]Music design: BED + CUES[/] - no music/bed.*, so "
                f"{legacy.name} is used AS the bed, with the "
                f"music/cues/ files layered on top.")
        elif legacy is not None:
            console.print(
                f"[yellow]Music design: LEGACY SINGLE TRACK[/] - {legacy.name}, "
                f"no music/bed.* and no music/cues/*. Add music/bed.mp3 + "
                f"music/cues/<mood>*.mp3 for the bed+cues design.")
            return legacy, False, "legacy single track"
        else:
            console.print("[yellow]Music design: NONE[/] - no music/bed.*, no "
                          "music/cues/* and no music.* - rendering with NO music.")
            return None, False, "no music"

    if not mood_cues and ending is None:
        console.print(
            "[cyan]Music design: BED ONLY[/] (no music/cues/<mood>*.* found). "
            "The bed runs under the whole recap, ducked under the voice and "
            "raised in holds. Add cue files for layered mood.")
        return bed, False, "bed only"

    plan = plan_cues(draft, timeline, cues, reveal_positions,
                     hold_windows) if mood_cues else []
    if ending is not None:
        # no cue starts after the ending; one running into it stops there
        _es = float(ending["start"])
        plan = [dict(p, end=min(p["end"], _es)) for p in plan
                if p["start"] < _es - 1.0]
    if not plan and ending is None:
        console.print(
            "[cyan]Music:[/] bed only - cues are present but nothing earned one "
            "(need a run of >= "
            f"{config.MUSIC_CUE_MIN_RUN} same-mood lines or a hold after a "
            "sad/reveal line).")
        return bed, False, "bed only (no cue earned)"

    out = work / "music_track.wav"
    ok = build_music_track(ff, pdir, out, total_dur, bed, plan,
                           reveal_positions, hold_windows,
                           film_speaks_windows=film_speaks_windows,
                           ending=ending)
    if not ok:
        return bed, False, "bed only (cue build failed)"

    _by_mood: dict[str, int] = {}
    if ending is not None:
        _by_mood["ending"] = 1
    for p in plan:
        _by_mood[p["mood"]] = _by_mood.get(p["mood"], 0) + 1
    console.print(
        f"[cyan]Music design: BED{' + CUES' if plan else ''}"
        f"{' + ENDING' if ending else ''}[/] - bed {bed.name}"
        + (" (legacy track promoted)" if bed_is_legacy else "") + " + "
        + ", ".join(f"{v} {k} cue(s)" for k, v in sorted(_by_mood.items()))
        + f" over {total_dur/60:.1f} min "
        f"(>= {config.MUSIC_CUE_MIN_GAP_SEC:.0f}s apart, bed dips "
        f"{config.MUSIC_CUE_BED_DIP_DB:.0f} dB under each cue).")
    for p in plan:
        console.print(f"[dim]    cue {p['start']:.0f}-{p['end']:.0f}s "
                      f"{p['mood']} ({p['file'].name}) - {p['why']}[/]")
    return out, True, ("bed" + (" + cues" if plan else "")
                       + (" + ending" if ending else ""))
