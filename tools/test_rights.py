# -*- coding: utf-8 -*-
"""test_rights.py - the rights ledger, the film check, and what a claim on a
render maps to (pipeline/rights.py, tools/claims.py, tools/probe_film.py).

  RANGES          Studio's '3:10-3:42' / '1:02:03-1:02:30' / '190-222' read;
                  a reversed or garbled range is refused
  LEDGER          records round-trip through the jsonl; a clean Checks counts
                  toward the lane's films; block rate = blocked / films
  CHECK           no rights.json -> STOP (template written); dead lane ->
                  STOP, then OK with accept_risk; a holder the ledger saw
                  Block -> STOP; public_domain without evidence -> STOP;
                  an unknown lane -> BAD; a filled medium lane -> OK
  HOLDER-WORDS    holder and claimant match on whole words: 'Bigscreen
                  Pictures' = 'Bigscreen Pictures LLC', 'SME' != 'Smeagol Films'
  WHERE           claimed output seconds -> the timeline lines (and the
                  intro) they cover
  FIX-AUDIO       an audio match on the film's track -> those lines get
                  film_audio:false and stems.film_audio_lines() drops them
                  (and only them); the same draft without it keeps them
  FIX-MUSIC       an audio match where the film's sound is off -> the
                  music, not the film: verdict check-music
  FIX-FILMSPEAKS  an audio match on a film_speaks unit names the unit (its
                  original mix cannot be muted by the stem flag)
  FIX-BLOCK       a Block on one picture segment -> rebind those lines; on
                  more than RIGHTS_BLOCK_SEGMENTS_FILM segments -> drop-film
  STATUS          a probe's worldwide picture Block stops the render (2);
                  a regional one, a clean probe, no result, or accept_risk
                  do not
  PROBE           (ffmpeg) a 90 s synthetic film -> a probe of the asked
                  length whose manifest maps probe seconds back to the film
  RUNPS1          run.ps1 checks rights before ingest and stops on 2, makes
                  the probe after ingest, and asks status before the render

    python tools/test_rights.py
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import config  # noqa: E402
from pipeline import rights as R  # noqa: E402
from pipeline import stems  # noqa: E402
import claims as C  # noqa: E402

LANES = {"dtv-thriller": {"risk": "medium", "why": "x"},
         "public-domain": {"risk": "low", "why": "x"},
         "anime": {"risk": "dead", "why": "x"}}


def _ts(s: float) -> str:
    return "00:%02d:%06.3f" % (int(s) // 60, s % 60)


def _draft():
    def ln(i, tag, a, b, **kw):
        d = {"id": i, "delivery": tag, "clip_start": _ts(a),
             "clip_end": _ts(b)}
        d.update(kw)
        return d
    return {"lines": [ln(1, "normal", 10, 14),
                      ln(2, "action", 20, 24),
                      ln(3, "action", 24, 28),
                      ln(4, "action", 28, 32),
                      ln(5, "normal", 40, 44),
                      ln(6, "tense", 50, 54, film_speaks_seconds=4.0),
                      ln(7, "normal", 60, 64)]}


TIMELINE = {"total_duration": 100.0, "intro_offset": 10.0, "lines": [
    {"id": 1, "out_start": 10.0, "out_end": 20.0},
    {"id": 2, "out_start": 20.0, "out_end": 30.0},
    {"id": 3, "out_start": 30.0, "out_end": 40.0},
    {"id": 4, "out_start": 40.0, "out_end": 50.0},
    {"id": 5, "out_start": 50.0, "out_end": 60.0},
    {"id": 6, "out_start": 60.0, "out_end": 70.0},
    {"id": 7, "out_start": 70.0, "out_end": 100.0}]}


def t_ranges():
    ok = (R.parse_range("3:10-3:42") == (190.0, 222.0)
          and R.parse_range("1:02:03-1:02:30") == (3723.0, 3750.0)
          and R.parse_range("190-222") == (190.0, 222.0)
          and R.parse_range("0:05.5 – 0:09") == (5.5, 9.0))
    bad = 0
    for s in ("3:42-3:10", "abc", "3:10", "1:2:3:4-5", "5-5"):
        try:
            R.parse_range(s)
        except ValueError:
            bad += 1
    return ok and bad == 5, f"4 forms read, {bad}/5 bad forms refused"


def t_ledger(tmp: Path):
    led = tmp / "l.jsonl"
    R.record("a", "", "none", stage="probe", lane="dtv-thriller", ledger=led)
    R.record("b", "Studio X", "block", match="video", stage="probe",
             lane="dtv-thriller", segments=[(1, 5)], ledger=led)
    R.record("b", "Studio X", "block", match="video", stage="final",
             lane="dtv-thriller", ledger=led)
    R.record("c", "Label Y", "monetize", match="audio", regions="us, de",
             stage="final", lane="tv-movie", ledger=led)
    recs = R.load(led)
    s = R.summary(recs)
    lane = s["lanes"]["dtv-thriller"]
    ok = (len(recs) == 4 and recs[3]["regions"] == ["US", "DE"]
          and lane == {"projects": 2, "blocked": 1, "block_rate": 0.5}
          and s["claimants"]["Studio X"]["block"] == 2
          and R.load(tmp / "none.jsonl") is None)
    try:
        R.record("d", "", "block", stage="probe", ledger=led)
        refused = False
    except ValueError:
        refused = True
    return ok and refused, (f"4 records, dtv-thriller {lane}, a claim "
                            f"without claimant refused={refused}, missing "
                            f"ledger -> None")


def t_check(tmp: Path):
    p = tmp / "film"
    p.mkdir()
    got = []
    v0, _ = R.check(p, [], LANES)
    got.append(v0 == "STOP")
    def put(**kw):
        d = dict(R.TEMPLATE)
        d.update(kw)
        (p / "rights.json").write_text(json.dumps(d), encoding="utf-8")
        return R.check(p, recs, LANES)
    recs = [{"project": "old", "film": "Old Film", "lane": "dtv-thriller",
             "claimant": "Bigscreen Pictures LLC", "policy": "block"}]
    v1, _ = put(lane="anime", holders=["Someone"])
    v2, _ = put(lane="anime", holders=["Someone"], accept_risk=True)
    v3, l3 = put(lane="dtv-thriller", holders=["Bigscreen Pictures"])
    v4, _ = put(lane="public-domain", basis="public_domain",
                holders=["nobody"])
    v5, _ = put(lane="nope", holders=["x"])
    v6, l6 = put(lane="dtv-thriller", holders=["Quiet Films"])
    v7, l7 = R.check(p, None, LANES)
    got += [v1 == "STOP", v2 == "OK", v3 == "STOP", v4 == "STOP",
            v5 == "BAD", v6 == "OK",
            v7 == "OK" and any("none yet" in x for x in l7)]
    ok = all(got)
    return ok, (f"missing/dead/dead+accept/known-blocker/pd-no-evidence/"
                f"bad-lane/clean/no-ledger = {[v0, v1, v2, v3, v4, v5, v6, v7]}"
                + ("" if ok else f" | {l3} | {l6}"))


def t_holder_words():
    recs = [{"claimant": "SME"}, {"claimant": "Bigscreen Pictures LLC"}]
    got = (len(R.holder_hits(["Smeagol Films"], recs)),
           len(R.holder_hits(["Bigscreen Pictures"], recs)),
           len(R.holder_hits(["sme"], recs)))
    return got == (0, 1, 1), f"(smeagol, bigscreen, sme) -> {got}"


def t_where():
    h = R.where(TIMELINE, [(5.0, 12.0), (31.0, 45.0)])
    ok = (h[0]["intro"] and h[0]["lines"] == [1]
          and not h[1]["intro"] and h[1]["lines"] == [3, 4])
    return ok, f"{[(x['segment'], x['intro'], x['lines']) for x in h]}"


def t_fix_audio():
    d = _draft()
    before = stems.film_audio_lines(d)
    plan = R.fix_plan(d, TIMELINE, [{"claimant": "L", "policy": "block",
                                     "match": "audio",
                                     "segments": [[30.5, 39.5]]}])
    n = R.apply_audio_off(d, [i for i in plan["audio_off"]
                              if i not in plan["film_speaks"]])
    after = stems.film_audio_lines(d)
    ok = (before == {2, 3, 4} and plan["verdict"] == "mute-film-audio"
          and plan["audio_off"] == [3] and n == 1 and after == {2, 4})
    return ok, (f"film audio {sorted(before)} -> verdict {plan['verdict']}, "
                f"mute {plan['audio_off']} -> {sorted(after)}")


def t_fix_music():
    plan = R.fix_plan(_draft(), TIMELINE, [{"claimant": "Music Co",
                                            "policy": "monetize",
                                            "match": "audio",
                                            "segments": [[51, 58]]}])
    ok = plan["verdict"] == "check-music" and plan["music_suspect"] == [5]
    return ok, f"verdict {plan['verdict']}, music on {plan['music_suspect']}"


def t_fix_filmspeaks():
    plan = R.fix_plan(_draft(), TIMELINE, [{"claimant": "S", "policy": "block",
                                            "match": "audio",
                                            "segments": [[61, 68]]}])
    ok = plan["film_speaks"] == [6] and plan["verdict"] == "mute-film-audio"
    return ok, f"film_speaks named {plan['film_speaks']}"


def t_fix_block():
    one = R.fix_plan(_draft(), TIMELINE, [{"claimant": "S", "policy": "block",
                                           "match": "video",
                                           "segments": [[51, 55]]}])
    many = R.fix_plan(_draft(), TIMELINE, [{
        "claimant": "S", "policy": "block", "match": "video",
        "segments": [[11, 12], [21, 22], [41, 42], [51, 52], [71, 72]]}])
    ok = (one["verdict"] == "rebind" and one["video_lines"] == [5]
          and many["verdict"] == "drop-film")
    return ok, (f"1 segment -> {one['verdict']} {one['video_lines']}; "
                f"5 segments -> {many['verdict']} (bar "
                f"{R.BLOCK_SEGMENTS_FILM})")


def t_status():
    def rec(pol, match="video", regions="worldwide"):
        return {"project": "p", "stage": "probe", "at": "2026-12-14T10:00:00",
                "claimant": "S", "policy": pol, "match": match,
                "regions": regions}
    cases = [
        (C.status([rec("block")], "p", None, False)[0], 2),
        (C.status([rec("block", regions=["DE"])], "p", None, False)[0], 0),
        (C.status([rec("block", match="audio")], "p", None, False)[0], 0),
        (C.status([rec("none")], "p", None, False)[0], 0),
        (C.status([], "p", None, False)[0], 0),
        (C.status(None, "p", None, False)[0], 0),
        (C.status([rec("block")], "p", None, True)[0], 0),
        # a result older than the probe file belongs to an earlier probe
        (C.status([rec("block")], "p", "2026-12-15T00:00:00", False)[0], 0),
    ]
    ok = all(g == w for g, w in cases)
    return ok, f"got {[g for g, _ in cases]} want {[w for _, w in cases]}"


def t_probe():
    import probe_film as PF
    name = "_selftest_rights"
    pdir = config.project_dir(name)
    if pdir.exists():
        shutil.rmtree(pdir)
    pdir.mkdir(parents=True)
    try:
        r = subprocess.run(
            [config.ffmpeg(), "-y", "-v", "error", "-f", "lavfi", "-i",
             "testsrc=size=320x240:rate=25:duration=90", "-f", "lavfi", "-i",
             "sine=frequency=440:duration=90", "-shortest", "-c:v",
             "libx264", "-preset", "ultrafast", "-c:a", "aac",
             str(pdir / "source.mp4")], capture_output=True,
            encoding="utf-8", errors="replace")
        if r.returncode != 0:
            return None, "NOT RUN: ffmpeg could not make the test film"
        with redirect_stdout(StringIO()):
            rc = PF.main([name, "--seconds", "36", "--clip", "6"])
        man = json.loads((pdir / "rights_probe.json").read_text(
            encoding="utf-8"))
        dur = PF.duration(pdir / "rights_probe.mp4")
        pieces = man["pieces"]
        back = C.probe_to_film(man, [(pieces[2]["probe_start"] + 1,
                                      pieces[2]["probe_start"] + 3)])
        want = (round(pieces[2]["film_start"] + 1, 2),
                round(pieces[2]["film_start"] + 3, 2))
        spread = pieces[0]["film_start"] < 10 and pieces[-1]["film_start"] > 70
        ok = (rc == 0 and len(pieces) == 6 and abs(dur - 36) < 1.5
              and back and abs(back[0][0] - want[0]) < 0.05 and spread)
        return ok, (f"{len(pieces)} pieces, {dur:.1f}s, first at "
                    f"{pieces[0]['film_start']}s, last at "
                    f"{pieces[-1]['film_start']}s; probe 2+1s -> film "
                    f"{back[:1]} (want {want})")
    finally:
        shutil.rmtree(pdir, ignore_errors=True)


def t_runps1():
    ps = (ROOT / "run.ps1").read_text(encoding="utf-8")
    i_chk = ps.find("tools\\claims.py check")
    i_ing = ps.find('Say "1. INGEST"')
    i_probe = ps.find("tools\\probe_film.py")
    i_cuts = ps.find('Say "2. CUT DETECTION')
    i_stat = ps.find("tools\\claims.py status")
    i_rend = ps.find("Recap @('render'")
    seg = ps[i_chk:i_ing]
    ok = (0 < i_chk < i_ing < i_probe < i_cuts
          and "-eq 2" in seg and "exit 0" in seg
          and 0 < i_stat < i_rend and "-eq 2" in ps[i_stat:i_rend])
    return ok, ("check before ingest (stops on 2), probe after ingest, "
                "status before render" if ok else
                f"positions {i_chk, i_ing, i_probe, i_cuts, i_stat, i_rend}")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="rights_t_"))
    tests = [("RANGES", t_ranges), ("LEDGER", lambda: t_ledger(tmp)),
             ("CHECK", lambda: t_check(tmp)),
             ("HOLDER-WORDS", t_holder_words), ("WHERE", t_where),
             ("FIX-AUDIO", t_fix_audio), ("FIX-MUSIC", t_fix_music),
             ("FIX-FILMSPEAKS", t_fix_filmspeaks), ("FIX-BLOCK", t_fix_block),
             ("STATUS", t_status), ("PROBE", t_probe), ("RUNPS1", t_runps1)]
    fails = 0
    try:
        for name, fn in tests:
            try:
                ok, msg = fn()
            except Exception as e:   # a crash is a failure, with its reason
                ok, msg = False, f"{type(e).__name__}: {e}"
            tag = "PASS" if ok else ("NOT RUN" if ok is None else "FAIL")
            print(f"  {tag:<7} {name:<15} {msg}")
            fails += 0 if ok else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("-" * 60)
    print(f"test_rights: {'all passed' if not fails else f'{fails} FAILURE(S)'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
