# -*- coding: utf-8 -*-
"""test_cue_on_track.py - music cues: built so they are heard, and judged
where the judgement means something (pipeline/music.py, audio_check.py).

Lost in the Stars' report said 9 of 11 cues were "not audible above the bed"
(-8.7 .. +2.6 dB on the finished mix). Rebuilt from the project's own files,
the music track showed 8 of those cues at +9 to +13 dB - and the three short
hold cues at +7.7, -0.8, +7.1, because their fade-out started 0.25 s in.

  FADES            cue_fades(): each fade at most half the cue, fade-out
                   ending at the cue's end (2.0 s -> 1.0/1.0/1.0, 6 s ->
                   1.75/4.25/1.75); the old formula gave a 2 s cue a fade-out
                   starting at 0.25 s
  SHORT-CUE-RISES  a 2 s cue built by build_music_track rises over the bed
                   on the track AND still sounds in its last half second; the
                   same build with the old fade arithmetic is silent there
  INSTRUMENT       why the check reads the track: synthetic cues lifted +10
                   dB and NOT lifted, measured on the track (apart by > 8 dB)
                   and on a mix with continuous narration (apart by < 1 dB -
                   the narrator is what that number measures)
  RENDER-WIRING    render judges MUSIC-CUE on the bed+cues track it built
                   (check_cues_on_track), never with check_cues_audible on
                   final.mp4; a cue track that could not be measured is
                   reported as not measured

    python tools/test_cue_on_track.py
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
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import config  # noqa: E402
from pipeline import audio_check as A  # noqa: E402
from pipeline import music as M  # noqa: E402

FF = config.ffmpeg()


def _ff(*args) -> None:
    subprocess.run([FF, "-v", "error", "-y", *args], check=True,
                   capture_output=True)


def t_fades():
    a = M.cue_fades(2.0, 1.75)
    b = M.cue_fades(6.0, 1.75)
    c = M.cue_fades(3.5, 1.75)
    old_st = max(0.0, 2.0 - 1.75)
    ok = (a == (1.0, 1.0, 1.0) and b == (1.75, 4.25, 1.75)
          and c == (1.75, 1.75, 1.75)
          and all(abs(st + fo - L) < 1e-6
                  for (fi, st, fo), L in ((a, 2.0), (b, 6.0), (c, 3.5)))
          and old_st == 0.25)
    return ok, f"2s {a}, 6s {b}, 3.5s {c}; the old fade-out start was {old_st}"


def _build(d: Path, fades=None) -> Path:
    pdir = d / "p"
    (pdir / "music" / "cues").mkdir(parents=True, exist_ok=True)
    _ff("-f", "lavfi", "-i", "anoisesrc=d=40:c=pink:a=0.25:r=48000",
        "-ac", "2", str(pdir / "music" / "bed.wav"))
    _ff("-f", "lavfi", "-i", "sine=f=330:d=40:r=48000", "-ac", "2",
        str(pdir / "music" / "cues" / "sad1.wav"))
    plan = [{"start": 20.0, "end": 22.0, "mood": "sad",
             "file": pdir / "music" / "cues" / "sad1.wav", "why": "test"}]
    out = pdir / "track.wav"
    keep = M.cue_fades
    if fades is not None:
        M.cue_fades = fades
    try:
        with redirect_stdout(StringIO()):
            M.build_music_track(FF, pdir, out, 40.0, pdir / "music" / "bed.wav",
                                plan, [], [], film_speaks_windows=[])
    finally:
        M.cue_fades = keep
    return out


def t_short_cue():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        good = _build(d / "g")
        old = _build(d / "o", fades=lambda L, f: (
            min(f, L / 2), max(0.0, L - f), min(f, L / 2)))
        cue = [{"at": 20.0, "dur": 2.0, "mood": "sad"}]
        ok_g, _f, rows_g = A.check_cues_on_track(good, cue)
        tail_g = A.rms_db(good, 21.35, 0.4)
        tail_o = A.rms_db(old, 21.35, 0.4)
        bed = A.rms_db(good, 15.0, 2.0)
        ok = (ok_g and rows_g[0]["lift_db"] >= A.CUE_LIFT_MIN_DB
              and tail_g > bed and tail_o < bed - 6)
        return ok, (f"lift {rows_g[0]['lift_db']:+.1f} dB; last 0.6 s at "
                    f"{tail_g:.1f} dB (fixed) vs {tail_o:.1f} dB (old), bed "
                    f"{bed:.1f} dB")


def t_instrument():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        _ff("-f", "lavfi", "-i", "anoisesrc=d=60:c=pink:a=0.3:r=48000",
            "-af", "volume='if(lt(mod(t,4),3),1,0)':eval=frame,"
            "lowpass=f=3500,highpass=f=120", "-ac", "2", str(d / "voice.wav"))
        _ff("-f", "lavfi", "-i", "anoisesrc=d=60:c=brown:a=0.2:r=48000",
            "-ac", "2", str(d / "bed.wav"))
        _ff("-f", "lavfi", "-i", "sine=f=330:d=60:r=48000", "-ac", "2",
            str(d / "cue.wav"))
        cues = [(15, 12), (40, 12)]

        def track(rel, out):
            inside = "+".join(f"between(t,{a},{a + n})" for a, n in cues)
            parts = [f"[0:a]loudnorm=I=-23,volume='if(gt({inside},0),0.2512,"
                     f"1)':eval=frame[b]"]
            ins, lab = ["-i", str(d / "bed.wav")], ["[b]"]
            for k, (a, n) in enumerate(cues):
                ins += ["-i", str(d / "cue.wav")]
                parts.append(f"[{k + 1}:a]loudnorm=I=-23,atrim=0:{n},"
                             f"asetpts=PTS-STARTPTS,volume={rel}dB,"
                             f"adelay={a * 1000}|{a * 1000},"
                             f"apad=whole_dur=60[c{k}]")
                lab.append(f"[c{k}]")
            parts.append("".join(lab) + f"amix=inputs={len(lab)}:"
                         "normalize=0:duration=first[m]")
            _ff(*ins, "-filter_complex", ";".join(parts), "-map", "[m]",
                "-t", "60", str(out))

        def mix(bus, out):
            _ff("-i", str(d / "voice.wav"), "-i", str(bus), "-filter_complex",
                "[0:a]loudnorm=I=-16[v];[1:a]volume=-22dB[mu];[v]asplit[v1]"
                "[sc];[mu][sc]sidechaincompress=threshold=0.05:ratio=8:"
                "attack=20:release=400[md];[v1][md]amix=inputs=2:"
                "normalize=0:duration=first[o]", "-map", "[o]", str(out))

        track(10, d / "tg.wav")
        track(0, d / "tb.wav")
        mix(d / "tg.wav", d / "mg.wav")
        mix(d / "tb.wav", d / "mb.wav")
        cl = [{"at": a, "dur": n, "mood": "tense"} for a, n in cues]

        def lifts(p):
            return [r["lift_db"] for r in A.cue_vs_bed(p, cl)]
        tg, tb, mg, mb = (lifts(d / f) for f in
                          ("tg.wav", "tb.wav", "mg.wav", "mb.wav"))
        track_gap = min(g - b for g, b in zip(tg, tb))
        mix_gap = max(abs(g - b) for g, b in zip(mg, mb))
        ok = track_gap > 8.0 and mix_gap < 1.0
        return ok, (f"on the track lifted {tg} vs dead {tb} (apart "
                    f">= {track_gap:.1f} dB); under narration {mg} vs {mb} "
                    f"(apart <= {mix_gap:.2f} dB)")


def t_wiring():
    src = (ROOT / "pipeline" / "render.py").read_text(encoding="utf-8")
    ok = ("check_cues_on_track(" in src
          and "check_cues_audible(final" not in src
          and "not measured: " in src
          and src.find("check_cues_on_track(") < src.find("_shutil.rmtree(work)"))
    return ok, ("MUSIC-CUE measured on the built track before _work/ is "
                "deleted; not-measured is reported" if ok else
                "render still judges cues on final.mp4, or after the track "
                "is gone")


def main() -> int:
    res = []
    for name, fn in (("FADES", t_fades), ("SHORT-CUE-RISES", t_short_cue),
                     ("INSTRUMENT", t_instrument),
                     ("RENDER-WIRING", t_wiring)):
        try:
            ok, msg = fn()
        except Exception as e:
            ok, msg = False, f"{type(e).__name__}: {e}"
        res.append((name, ok, msg))
    fails = 0
    for n, ok, msg in res:
        print(f"  {'PASS' if ok else 'FAIL'}  {n:<16} {msg}")
        fails += 0 if ok else 1
    print("-" * 60)
    print(f"test_cue_on_track: "
          f"{'all passed' if not fails else f'{fails} FAILURE(S)'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
