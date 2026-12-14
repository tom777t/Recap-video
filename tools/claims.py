# -*- coding: utf-8 -*-
"""claims.py - the channel's record of YouTube Checks results, and what to do
about a claim (pipeline/rights.py says why).

    python tools/claims.py check  <project>
        before any work: rights.json filled in, lane not dead, holders not
        known blockers. exit 0 go, 2 stop for a person, 1 the file is wrong.

    python tools/claims.py add <project> --stage probe|final|published
            --claimant "<as Studio shows it>" --policy block|monetize|track
            --match video|audio|both --region worldwide|US,DE
            --at 3:10-3:42 [--at 7:01-7:15 ...]
    python tools/claims.py add <project> --stage probe --clean
        one line per claim Studio lists (Copyright > See details). A clean
        Checks is recorded too: it is what makes a lane's block rate.

    python tools/claims.py where <project> [--stage final]
        each claimed segment -> the draft lines (or the intro) carrying it;
        for a probe, -> the film seconds and the draft lines using them

    python tools/claims.py fix <project> [--apply]
        the plan for the latest final/published Checks: mute the film's own
        sound on lines with an audio match, name film_speaks units to drop,
        name lines whose picture is Blocked, or say the film itself is
        Blocked. --apply writes film_audio:false into draft.json (backup
        draft.pre_claims.json); then re-render with -From render.

    python tools/claims.py report
        per claimant and per lane: results, Blocks, block rate.

    python tools/claims.py status <project>
        run.ps1 before the render: the probe's Checks result; exit 2 when
        it was a worldwide Block on the picture (and accept_risk is not set).

The ledger lives outside the repo (<repo>/../channel/rights.jsonl, or
CHANNEL_DIR): claimants and outcomes are business data and the repo is
public.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import config  # noqa: E402
from pipeline import rights as R  # noqa: E402


def _json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def _film_and_lane(pdir: Path) -> tuple[str, str]:
    r = _json(pdir / "rights.json") or {}
    f = _json(pdir / "film_facts.json") or {}
    return str(f.get("title") or ""), str(r.get("lane") or "")


def _since(path: Path) -> str | None:
    """The file's modification time as an ISO string (None if absent):
    Checks results recorded after a render belong to that render."""
    from datetime import datetime
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).isoformat(
            timespec="seconds")
    except OSError:
        return None


def latest(records: list, project: str, stages: tuple,
           since: str | None = None) -> list:
    """The claims of the most recent Checks of this project at these
    stages. With `since` (the render's time): every record made after it.
    Without: every record sharing the newest one's stage and day."""
    mine = [r for r in records or [] if r.get("project") == project
            and r.get("stage") in stages]
    if since:
        return [r for r in mine if str(r.get("at", "")) >= since]
    if not mine:
        return []
    last = mine[-1]
    key = (last.get("stage"), str(last.get("at", ""))[:10])
    return [r for r in mine if (r.get("stage"), str(r.get("at", ""))[:10])
            == key]


def probe_to_film(manifest: dict, segs: list) -> list:
    """Probe seconds -> film seconds, through the probe's pieces."""
    out = []
    for a, b in segs:
        for p in manifest.get("pieces") or []:
            lo, hi = max(a, p["probe_start"]), min(b, p["probe_end"])
            if hi - lo > 0.05:
                off = p["film_start"] - p["probe_start"]
                out.append((round(lo + off, 2), round(hi + off, 2)))
    return out


def lines_on_film(draft: dict, film_segs: list) -> list:
    hit = []
    for ln in draft.get("lines") or []:
        try:
            from pipeline.draft import parse_ts
            a, b = parse_ts(ln.get("clip_start")), parse_ts(ln.get("clip_end"))
        except Exception:
            continue
        if any(min(b, y) - max(a, x) >= R.MIN_OVERLAP_SEC for x, y in film_segs):
            hit.append(ln.get("id"))
    return hit


def _hms(s: float) -> str:
    s = float(s)
    h, m = int(s // 3600), int(s % 3600 // 60)
    return f"{h}:{m:02d}:{s % 60:05.2f}" if h else f"{m}:{s % 60:05.2f}"


# --------------------------------------------------------------------------- #
def cmd_check(a) -> int:
    pdir = config.project_dir(a.project)
    rp = pdir / "rights.json"
    made = not rp.exists()
    if made:
        pdir.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(R.TEMPLATE, indent=2, ensure_ascii=False)
                      + "\n", encoding="utf-8")
    verdict, lines = R.check(pdir, R.load())
    print(f"RIGHTS: {verdict}")
    if made:
        print(f"  wrote a template: {rp} - fill it in once for this film")
    for ln in lines:
        print(f"  {ln}")
    return {"OK": 0, "STOP": 2}.get(verdict, 1)


def cmd_add(a) -> int:
    pdir = config.project_dir(a.project)
    film, lane = _film_and_lane(pdir)
    try:
        segs = [R.parse_range(s) for s in (a.at or [])]
        if a.clean:
            rec = R.record(a.project, "", "none", stage=a.stage, lane=lane,
                           film=film, note=a.note or "")
        else:
            if not a.policy:
                print("add: --policy is required (or --clean)")
                return 1
            rec = R.record(a.project, a.claimant or "", a.policy,
                           match=a.match, regions=a.region, segments=segs,
                           stage=a.stage, lane=lane, film=film,
                           note=a.note or "")
    except ValueError as e:
        print(f"add: {e}")
        return 1
    what = ("clean (no claim)" if rec["policy"] == "none" else
            f"{rec['claimant']}: {rec['policy']} / {rec['match']} / "
            f"{rec['regions'] if isinstance(rec['regions'], str) else ','.join(rec['regions'])}"
            f" / {len(rec['segments'])} segment(s)")
    print(f"recorded [{rec['stage']}] {a.project}: {what}")
    print(f"  ledger: {R.LEDGER}")
    if not lane:
        print("  note: rights.json has no lane yet - the lane block rate "
              "cannot count this film")
    return 0


def cmd_where(a) -> int:
    pdir = config.project_dir(a.project)
    recs = R.load()
    if recs is None:
        print(f"where: no ledger at {R.LEDGER}")
        return 1
    stages = (a.stage,) if a.stage else ("final", "published", "probe")
    since = (_since(pdir / "rights_probe.mp4") if stages == ("probe",)
             else None)
    claims = [c for c in latest(recs, a.project, stages, since=since)
              if c.get("policy") != "none"]
    if not claims:
        print(f"where: no claim recorded for {a.project} at "
              f"{'/'.join(stages)}")
        return 0
    draft = _json(pdir / "draft.json") or {}
    for c in claims:
        segs = [tuple(s) for s in c.get("segments") or []]
        print(f"{c['claimant']} - {c['policy']} / {c['match']} "
              f"[{c['stage']}]")
        if c["stage"] == "probe":
            man = _json(pdir / "rights_probe.json")
            if not man:
                print("  no rights_probe.json - cannot map the probe back")
                continue
            fs = probe_to_film(man, segs)
            for x, y in fs:
                print(f"  film {_hms(x)}-{_hms(y)}")
            if draft:
                ids = lines_on_film(draft, fs)
                print(f"  draft lines on that footage: "
                      f"{', '.join(str(i) for i in ids) or 'none'}")
            continue
        tl = _json(pdir / "timeline.json")
        if not tl:
            print("  no timeline.json - render first")
            continue
        for h in R.where(tl, segs):
            x, y = h["segment"]
            on = ", ".join(str(i) for i in h["lines"]) or "no line"
            print(f"  {_hms(x)}-{_hms(y)}: lines {on}"
                  + ("  (+ intro montage)" if h["intro"] else ""))
    return 0


def cmd_fix(a) -> int:
    pdir = config.project_dir(a.project)
    recs = R.load()
    if recs is None:
        print(f"fix: no ledger at {R.LEDGER} - record the Checks first "
              f"(tools/claims.py add)")
        return 1
    claims = latest(recs, a.project, ("final", "published"),
                    since=_since(pdir / "timeline.json"))
    if not claims:
        print(f"fix: no final/published Checks recorded for {a.project} "
              f"since its last render (timeline.json)")
        return 1
    draft = _json(pdir / "draft.json")
    tl = _json(pdir / "timeline.json")
    if not draft or not tl:
        print("fix: needs draft.json and timeline.json (the render the "
              "claims were found on)")
        return 1
    plan = R.fix_plan(draft, tl, claims)
    v = plan["verdict"]
    print(f"CLAIMS-FIX: {v}")
    for n in plan["notes"]:
        print(f"  {n}")
    if v == "drop-film":
        print(f"  Blocked picture on {plan['blocked_segments']} segment(s), "
              f"{plan['blocked_share']:.0%} of the video. This is the owner's "
              f"policy on the FILM: other shots of it match the same "
              f"reference. Record it and choose another film; the ledger "
              f"will stop this owner next time (tools/claims.py check).")
        return 2
    if plan["video_lines"]:
        print(f"  picture Blocked on line(s) "
              f"{', '.join(str(i) for i in plan['video_lines'])}: rebind "
              f"them to footage outside the claimed segments, or cut them; "
              f"then re-render and run Checks again")
    if plan["intro"]:
        print("  a claimed segment reaches the intro montage: re-render "
              "(the intro picks again) and run Checks again")
    mute = [i for i in plan["audio_off"] if i not in plan["film_speaks"]]
    if plan["film_speaks"]:
        print(f"  film_speaks unit(s) on line(s) "
              f"{', '.join(str(i) for i in plan['film_speaks'])} play the "
              f"film's ORIGINAL sound in a claimed segment: drop the unit "
              f"(remove film_speaks_seconds) or the claim stays")
    if mute:
        print(f"  mute the film's sound on line(s) "
              f"{', '.join(str(i) for i in mute)}")
        if a.apply:
            dp = pdir / "draft.json"
            shutil.copy2(dp, pdir / "draft.pre_claims.json")
            n = R.apply_audio_off(draft, mute)
            dp.write_text(json.dumps(draft, indent=2, ensure_ascii=False)
                          + "\n", encoding="utf-8")
            print(f"  applied: film_audio:false on {n} line(s) "
                  f"(backup draft.pre_claims.json)")
            print(f"  next: .\\run.ps1 -Project {a.project} -From render, "
                  f"then Checks again")
        else:
            print("  (dry run - add --apply to write it)")
    if v in ("clean", "keep") and not plan["notes"]:
        print("  nothing to change")
    return 0


def status(records: list | None, project: str, probe_since: str | None,
           accept_risk: bool) -> tuple[int, list]:
    """(exit, lines) for run.ps1 before the render: 2 = the probe's Checks
    found a worldwide Block on the picture and nobody accepted the risk."""
    if records is None:
        return 0, ["CLAIMS: no ledger yet - probe not checked "
                   "(tools/probe_film.py, then tools/claims.py add)"]
    got = latest(records, project, ("probe",), since=probe_since)
    if not got:
        return 0, [f"CLAIMS: no probe result recorded for {project} - "
                   f"the render goes ahead without knowing the owner's "
                   f"policy"]
    acting = [c for c in got if c.get("policy") != "none"]
    if not acting:
        return 0, ["CLAIMS: probe clean - Checks found no claim"]
    out, stop = [], False
    for c in acting:
        reg = c.get("regions")
        reg_s = reg if isinstance(reg, str) else ",".join(reg or [])
        out.append(f"CLAIMS: probe {c.get('claimant')}: {c.get('policy')} / "
                   f"{c.get('match')} / {reg_s}")
        if (c.get("policy") == "block" and reg == "worldwide"
                and c.get("match") in ("video", "both", "unknown")):
            stop = True
    if stop and accept_risk:
        out.append("  accept_risk is set in rights.json - rendering anyway")
        return 0, out
    if not stop:
        out.append("  no worldwide Block on the picture - the render goes "
                   "ahead; tools/claims.py fix after its own Checks")
    return (2 if stop else 0), out


def cmd_status(a) -> int:
    pdir = config.project_dir(a.project)
    r = _json(pdir / "rights.json") or {}
    code, lines = status(R.load(), a.project,
                         _since(pdir / "rights_probe.mp4"),
                         bool(r.get("accept_risk")))
    for ln in lines:
        print(f"  {ln}")
    return code


def cmd_report(a) -> int:
    recs = R.load()
    if recs is None:
        print(f"report: no ledger yet at {R.LEDGER}")
        return 0
    s = R.summary(recs)
    print(f"{len(recs)} result(s) in {R.LEDGER}")
    print("by claimant:")
    for k, v in sorted(s["claimants"].items(),
                       key=lambda kv: -kv[1]["block"]):
        print(f"  {k:<32} claims {v['claims']:>3}  block {v['block']:>3}  "
              f"monetize {v['monetize']:>3}  track {v['track']:>3}")
    print("by lane:")
    for k, v in sorted(s["lanes"].items()):
        print(f"  {k:<20} films {v['projects']:>3}  blocked "
              f"{v['blocked']:>3}  ({v['block_rate']:.0%})")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check")
    p.add_argument("project")
    p = sub.add_parser("add")
    p.add_argument("project")
    p.add_argument("--stage", choices=R.STAGES, required=True)
    p.add_argument("--claimant")
    p.add_argument("--policy", choices=R.POLICIES[1:])
    p.add_argument("--match", choices=R.MATCHES, default="unknown")
    p.add_argument("--region", default="worldwide")
    p.add_argument("--at", action="append",
                   help="claimed segment as Studio shows it, e.g. 3:10-3:42")
    p.add_argument("--clean", action="store_true",
                   help="Checks found no claim")
    p.add_argument("--note")
    p = sub.add_parser("where")
    p.add_argument("project")
    p.add_argument("--stage", choices=R.STAGES)
    p = sub.add_parser("fix")
    p.add_argument("project")
    p.add_argument("--apply", action="store_true")
    sub.add_parser("report")
    p = sub.add_parser("status")
    p.add_argument("project")
    a = ap.parse_args(argv)
    return {"check": cmd_check, "add": cmd_add, "where": cmd_where,
            "fix": cmd_fix, "report": cmd_report,
            "status": cmd_status}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
