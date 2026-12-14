# -*- coding: utf-8 -*-
"""probe_film.py - a short sample of the film to put through YouTube's
Checks BEFORE the pipeline spends hours on it.

A claim is the owner's policy on the FILM, so a few minutes of the film
already tell what the full recap will meet: is the film in Content ID, who
claims it, and is the policy Block or Monetize. The channel's first uploads
learned that only after the whole video was made.

    python tools/probe_film.py <project>              # ~3 min sample
    python tools/probe_film.py <project> --seconds 120 --clip 10

What it uses: the draft's own windows when draft.json exists (the footage the
recap will really show), otherwise clips spread evenly across the film
(skipping the first and last 3%: logos and credits are not the film).

Writes, in the project folder (both git-ignored):
  rights_probe.mp4    640 px wide, low bitrate - Content ID matches it, and
                      it uploads in a minute
  rights_probe.json   which second of the probe is which second of the film,
                      so tools/claims.py can map a claimed probe segment back
                      to the film and to the draft lines that use it

Then, by hand (the upload is the owner's act):
  1. YouTube Studio > Create > Upload > rights_probe.mp4, visibility PRIVATE
  2. wait for Checks (about 3 minutes), open Copyright > See details
  3. record it:  python tools/claims.py add <project> --stage probe ...
     (or --clean if Checks found nothing)
  4. DELETE the probe video from the channel. It is raw film footage and is
     never published.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import config  # noqa: E402

RUN = dict(capture_output=True, encoding="utf-8", errors="replace")


def duration(path: Path) -> float:
    r = subprocess.run([config.ffprobe(), "-v", "error", "-show_entries",
                        "format=duration", "-of", "csv=p=0", str(path)], **RUN)
    try:
        return float((r.stdout or "").strip())
    except ValueError:
        return 0.0


def _ts(v) -> float | None:
    if v is None:
        return None
    s = str(v).strip()
    try:
        if ":" not in s:
            return float(s)
        parts = [float(p) for p in s.split(":")]
        while len(parts) < 3:
            parts.insert(0, 0.0)
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    except ValueError:
        return None


def draft_windows(pdir: Path) -> list:
    """The draft's clip windows, merged, in film order."""
    try:
        d = json.loads((pdir / "draft.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    win = []
    for ln in d.get("lines") or []:
        a, b = _ts(ln.get("clip_start")), _ts(ln.get("clip_end"))
        if a is not None and b is not None and b > a:
            win.append((a, b))
    win.sort()
    merged: list = []
    for a, b in win:
        if merged and a <= merged[-1][1] + 0.5:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def pick(film_len: float, total: float, clip: float, windows: list) -> list:
    """(film_start, length) pieces adding up to about `total` seconds,
    spread over the whole film so every part of it is asked about."""
    n = max(1, int(round(total / clip)))
    if windows:
        # spread n picks across the draft's windows, in proportion to film
        # position: piece k comes from the window nearest k/n of the way
        out = []
        cover = [(a, b) for a, b in windows if b - a >= 1.0]
        if not cover:
            cover = windows
        for k in range(n):
            a, b = cover[min(len(cover) - 1, int(k * len(cover) / n))]
            ln = min(clip, b - a)
            mid = a + (b - a - ln) / 2
            if not out or abs(out[-1][0] - mid) > 0.5:
                out.append((round(mid, 2), round(ln, 2)))
        return out
    lo, hi = film_len * 0.03, film_len * 0.97 - clip
    if hi <= lo:
        return [(0.0, round(min(clip, film_len), 2))]
    step = (hi - lo) / max(1, n - 1) if n > 1 else 0
    return [(round(lo + k * step, 2), clip) for k in range(n)]


def build(src: Path, pieces: list, out: Path) -> list:
    """Encode the pieces into one small file. Returns the manifest rows."""
    ff = config.ffmpeg()
    tmp = Path(tempfile.mkdtemp(prefix="rprobe_"))
    parts, rows, at = [], [], 0.0
    for i, (a, ln) in enumerate(pieces):
        p = tmp / f"p{i:03d}.mp4"
        r = subprocess.run(
            [ff, "-y", "-v", "error", "-ss", f"{a:.3f}", "-t", f"{ln:.3f}",
             "-i", str(src), "-map", "0:v:0", "-map", "0:a:0?",
             "-vf", "scale=640:-2,fps=25", "-c:v", "libx264",
             "-preset", "veryfast", "-crf", "30", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-ar", "44100",
             str(p)], **RUN)
        if r.returncode != 0 or not p.exists():
            raise RuntimeError(f"piece {i} at {a:.1f}s failed: "
                               f"{(r.stderr or '').strip()[-300:]}")
        got = duration(p) or ln
        parts.append(p)
        rows.append({"probe_start": round(at, 3),
                     "probe_end": round(at + got, 3),
                     "film_start": round(a, 3),
                     "film_end": round(a + got, 3)})
        at += got
    lst = tmp / "list.txt"
    lst.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts),
                   encoding="utf-8")
    r = subprocess.run([ff, "-y", "-v", "error", "-f", "concat", "-safe", "0",
                        "-i", str(lst), "-c", "copy", "-movflags", "+faststart",
                        str(out)], **RUN)
    if r.returncode != 0 or not out.exists():
        raise RuntimeError(f"join failed: {(r.stderr or '').strip()[-300:]}")
    for p in parts + [lst]:
        try:
            p.unlink()
        except OSError:
            pass
    try:
        tmp.rmdir()
    except OSError:
        pass
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("project")
    ap.add_argument("--seconds", type=float, default=180.0,
                    help="probe length (default 180)")
    ap.add_argument("--clip", type=float, default=12.0,
                    help="length of each piece (default 12)")
    ap.add_argument("--source", default=None,
                    help="film file (default projects/<p>/source.mp4)")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    pdir = config.project_dir(a.project)
    src = Path(a.source) if a.source else pdir / "source.mp4"
    out, man = pdir / "rights_probe.mp4", pdir / "rights_probe.json"
    if out.exists() and man.exists() and not a.force:
        print(f"probe: {out} already made (--force to remake)")
        return 0
    if not src.exists():
        print(f"probe: no film at {src}")
        return 1
    film_len = duration(src)
    if film_len <= 0:
        print(f"probe: cannot read the length of {src}")
        return 1
    wins = draft_windows(pdir)
    pieces = pick(film_len, a.seconds, a.clip, wins)
    try:
        rows = build(src, pieces, out)
    except RuntimeError as e:
        print(f"probe: {e}")
        return 1
    man.write_text(json.dumps({
        "project": a.project, "source": str(src),
        "from": "draft windows" if wins else "spread over the film",
        "pieces": rows}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    total = rows[-1]["probe_end"] if rows else 0.0
    print(f"probe: {out.name} - {len(rows)} piece(s), {total:.0f}s, from "
          f"{'the draft windows' if wins else 'across the whole film'}")
    print("  1. YouTube Studio > Upload > rights_probe.mp4, visibility PRIVATE")
    print("  2. wait for Checks (~3 min) > Copyright > See details")
    print(f"  3. python tools/claims.py add {a.project} --stage probe "
          f"--claimant \"<as shown>\" --policy block|monetize|track "
          f"--match video|audio|both --at 0:12-0:40")
    print(f"     (nothing found: python tools/claims.py add {a.project} "
          f"--stage probe --clean)")
    print("  4. DELETE the probe from the channel - it is raw film, never "
          "published")
    return 0


if __name__ == "__main__":
    sys.exit(main())
