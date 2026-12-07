"""Remove a channel from the panel, permanently and in one pass.

Takes a @handle, a channel id, or an exact roster name, as arguments or via a
newline/comma separated CHANNELS env var. Dry run by default; `--write`
commits. An ambiguous or unmatched token aborts before anything is touched.

`--write` does four things, in this order:

1. Drops the roster.csv line, so sync.py stops emitting the channel and
   ingest.py stops walking it. This is the only durable half.
2. Drops the channels.csv line, so chart.py stops resolving the name, the
   link and the avatar now rather than at the next sync.
3. Sets every active tracks.csv row to status `gone`, so the channel leaves
   the music chart, the artist chart and the newest feed, and ingest's
   `known` set keeps the videos from ever being re-added.
4. Strips its entries from the carry-over archive and reranks it, so the
   channel does not squat at 0 views gained until Thursday. carry_over()
   reads that file and nothing else.

`gone` is one-way by hand: set the rows back to `active` and re-add the handle
to roster.csv to restore the channel, then run sync.py.

Optional:
  --credits   also drop credits.csv rows, so the channel stops appearing as a
              guest on other artists' rows
  --ledger    also write the video ids to rejects.csv as `not_vtuber`, which
              survives a tracks.csv wipe (reset.py)
  --no-ghost  skip step 4

data/history/ is never touched. Frozen weeks keep the channel, which is
correct — it was on those charts.
"""

import argparse
import csv
import json
import os
import re
import sys
from datetime import date, timedelta

from chart import choose_window, past_week_for
from musicgate import is_office

ROSTER = "roster.csv"
CHANNELS = "data/channels.csv"
TRACKS = "data/tracks.csv"
REJECTS = "data/rejects.csv"
CREDITS = "data/credits.csv"
ARCHIVE = "data/archive"
RCOLS = ["video_id", "channel_id", "channel_name", "song_title",
         "rejected_at", "date"]
PRUNE_DAYS = 365
SAMPLE = 15


def roster_key(line):
    rec = next(csv.reader([line]), [])
    name = (rec[0] if rec else "").strip()
    handle = (rec[1] if len(rec) > 1 else "").strip()
    return name, handle


def read_lines(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return f.read().splitlines()


def read_channels():
    out = {}
    if not os.path.exists(CHANNELS):
        return out
    with open(CHANNELS, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            cid = (r.get("channel_id") or "").strip()
            if cid:
                out[cid] = ((r.get("name") or "").strip(),
                            (r.get("handle") or "").strip())
    return out


def read_csv(path):
    if not os.path.exists(path):
        return None, []
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        return reader.fieldnames, list(reader)


def write_csv(path, fields, rows):
    tmp = path + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, path)


def write_lines(path, lines):
    if lines and not lines[-1].strip():
        lines = lines[:-1]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)


def drop_channel_rows(ids):
    if not os.path.exists(CHANNELS):
        return
    with open(CHANNELS, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames
        if not fields:
            return
        kept = [r for r in reader if r.get("channel_id") not in ids]
    write_csv(CHANNELS, fields, kept)


def resolve(token, roster, by_id, tracks):
    """-> (line indices, channel ids, error). Nothing is guessed."""
    tok = token.strip()
    low = tok.lower()
    is_id = low.startswith("uc") and len(tok) >= 20
    by_handle = {h.lower(): cid for cid, (_, h) in by_id.items() if h}
    by_name = {}
    for cid, (name, _) in by_id.items():
        if name:
            by_name.setdefault(name.lower(), set()).add(cid)

    lines, ids = set(), set()
    if is_id:
        if tok in by_id:
            ids.add(tok)
    elif low.startswith("@"):
        if low in by_handle:
            ids.add(by_handle[low])
    else:
        ids |= by_name.get(low, set())

    if not is_id:
        for i, line in enumerate(roster):
            name, handle = roster_key(line)
            if low.startswith("@"):
                if handle.lower() != low:
                    continue
            elif name.lower() != low:
                continue
            lines.add(i)
            cid = by_handle.get(handle.lower())
            if cid:
                ids.add(cid)

    if not lines and not ids:
        return lines, ids, f"not found: {token}"
    if len(ids) > 1:
        names = ", ".join(sorted(by_id[c][0] or c for c in ids))
        return lines, ids, f"ambiguous: {token} matches {names}"

    # A roster line with no resolvable id still has to reach the tracks.
    if not ids and lines:
        names = {roster_key(roster[i])[0].lower() for i in lines}
        cand = {r.get("channel_id") for r in tracks
                if (r.get("artist_name") or "").lower() in names
                and r.get("channel_id")}
        if len(cand) == 1:
            ids = cand
            print(f"  note: id recovered from tracks.csv for {token}")
        elif not cand:
            return lines, ids, f"no channel_id for {token} — run sync.py first"
    return lines, ids, None


def ghost_target():
    _, end, _ = choose_window()
    return past_week_for(end)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("channel", nargs="*",
                    help="@handle, channel id, or exact roster name")
    ap.add_argument("--write", action="store_true", help="commit the removal")
    ap.add_argument("--credits", action="store_true",
                    help="also drop credits.csv rows")
    ap.add_argument("--ledger", action="store_true",
                    help="also ledger ids as not_vtuber")
    ap.add_argument("--no-ghost", action="store_true",
                    help="leave the carry-over archive alone")
    ap.add_argument("--limit", type=int, default=SAMPLE,
                    help="sample rows to print")
    args = ap.parse_args()

    tokens = args.channel or [
        t.strip() for t in re.split(r"[\n,]+", os.environ.get("CHANNELS", ""))
        if t.strip()
    ]
    if not tokens:
        print("no channel given")
        sys.exit(1)

    roster = read_lines(ROSTER)
    by_id = read_channels()
    tfields, tracks = read_csv(TRACKS)
    cfields, credits = read_csv(CREDITS)

    plans, errors, seen = [], [], set()
    for token in tokens:
        lines, ids, err = resolve(token, roster[1:], by_id, tracks)
        lines = {i + 1 for i in lines}
        if err:
            errors.append(err)
            continue
        cid = next(iter(ids))
        if cid in seen:
            print(f"  note: {token} already queued, skipping")
            continue
        seen.add(cid)
        name, handle = by_id.get(cid, ("", ""))
        rows = [r for r in tracks if r.get("channel_id") == cid]
        active = [r for r in rows if r.get("status", "active") == "active"]
        plans.append({
            "cid": cid, "name": name, "handle": handle, "lines": lines,
            "rows": rows, "active": active,
            "collabs": [r for r in active if "/" in (r.get("artists") or "")],
            "crows": [r for r in (credits or []) if r.get("channel_id") == cid],
        })

    if errors:
        for err in errors:
            print(f"ERROR {err}")
        print("nothing touched")
        sys.exit(1)

    ids = {p["cid"] for p in plans}

    # Read the carry-over week once, strip by the whole set, write once.
    week = None if args.no_ghost else ghost_target()
    archive, apath = None, ""
    if week:
        apath = os.path.join(ARCHIVE, f"{week}.json")
        if os.path.exists(apath):
            with open(apath, encoding="utf-8") as f:
                archive = json.load(f)

    for p in plans:
        ents = (archive or {}).get("entries") or []
        arts = (archive or {}).get("artists") or []
        p["titles"] = [e.get("title") or e.get("video_id") or ""
                       for e in ents if (e.get("channel_id") or "") in ids]
        p["ghosts"] = [a.get("name") or ""
                       for a in arts if (a.get("channel_id") or "") in ids]

        print(f"\n{p['name'] or p['cid']} ({p['handle'] or 'no handle'}) · {p['cid']}")
        print(f"  roster line(s): {len(p['lines'])}"
              + ("" if p["lines"] else "  (already clean, or the handle differs)"))
        print(f"  channel row:    {'yes' if p['cid'] in by_id else 'absent'}")
        print(f"  active track(s): {len(p['active'])} of {len(p['rows'])} row(s)")
        if not p["active"] and p["rows"]:
            print("    all rows already retired")
        if p["collabs"]:
            print(f"    {len(p['collabs'])} collab(s) — those videos leave the "
                  f"chart for the partner too")
        if p["crows"] and not args.credits:
            print(f"    {len(p['crows'])} credits.csv row(s) kept — pass "
                  f"--credits to drop them")
        if p["titles"] or p["ghosts"]:
            print(f"    carry-over: {len(p['titles'])} song(s), "
                  f"{len(p['ghosts'])} artist(s) out of {week}")
        if p["name"] and is_office(p["name"]):
            print("    office — this drops the channel, not the whole roster")

        for r in p["active"][:args.limit]:
            print(f"    - {(r.get('video_name') or '')[:76]}")
        if len(p["active"]) > args.limit:
            print(f"    … {len(p['active']) - args.limit} more")

    if not args.write:
        print("\ndry run — pass --write to commit")
        return

    drop_lines = set()
    for p in plans:
        drop_lines |= p["lines"]
    if drop_lines:
        write_lines(ROSTER, [ln for i, ln in enumerate(roster)
                             if i not in drop_lines])

    drop_channel_rows(ids)

    flipped = 0
    for r in tracks:
        if r.get("channel_id") in ids and r.get("status", "active") == "active":
            r["status"] = "gone"
            flipped += 1
    if tfields:
        write_csv(TRACKS, tfields, tracks)

    if args.credits and cfields:
        write_csv(CREDITS, cfields,
                  [r for r in credits if r.get("channel_id") not in ids])

    if archive:
        for key in ("entries", "artists"):
            keep = [x for x in archive.get(key) or []
                    if (x.get("channel_id") or "") not in ids]
            for i, x in enumerate(keep, start=1):
                x["rank"] = i
            archive[key] = keep
        with open(apath, "w", encoding="utf-8") as f:
            json.dump(archive, f, ensure_ascii=False, indent=2)

    if args.ledger:
        rejects = {}
        if os.path.exists(REJECTS):
            with open(REJECTS, newline="", encoding="utf-8") as f:
                rejects = {r["video_id"]: r for r in csv.DictReader(f)
                           if r.get("video_id")}
        today = date.today().isoformat()
        cutoff = (date.today() - timedelta(days=PRUNE_DAYS)).isoformat()
        for p in plans:
            for r in p["rows"]:
                vid = r.get("video_id")
                if not vid or vid in rejects:
                    continue
                rejects[vid] = {
                    "video_id": vid, "channel_id": p["cid"],
                    "channel_name": p["name"],
                    "song_title": r.get("video_name", ""),
                    "rejected_at": "not_vtuber", "date": today,
                }
        keep = [r for r in rejects.values() if (r.get("date") or "") >= cutoff]
        write_csv(REJECTS, RCOLS,
                  sorted(keep, key=lambda r: (r.get("channel_name") or "",
                                              r.get("date") or "")))

    print(f"\ndropped {len(plans)} channel(s) · {flipped} track(s) retired")
    print("next: python sync.py, then python chart.py, then python newest.py")
    print("commit: drop " + ", ".join(p["name"] or p["cid"] for p in plans))


if __name__ == "__main__":
    main()
