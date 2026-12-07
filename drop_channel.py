"""Remove a channel from the panel, permanently and in one pass.

Takes a @handle, a channel id, or an exact roster name. Dry run by default;
`--write` commits. An ambiguous or unmatched token aborts before anything is
touched.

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
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)


def resolve(token, roster, by_id):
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
    return lines, ids, None


def ghost_target():
    _, end, _ = choose_window()
    return past_week_for(end)


def plan_ghost(week, ids):
    """Strip the channel from the carry-over week and rerank what is left."""
    path = os.path.join(ARCHIVE, f"{week}.json") if week else ""
    if not path or not os.path.exists(path):
        return None, [], []
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    titles, artists = [], []
    for key in ("entries", "artists"):
        keep = []
        for item in data.get(key) or []:
            if (item.get("channel_id") or "") in ids:
                if key == "entries":
                    titles.append(item.get("title") or item.get("video_id") or "")
                else:
                    artists.append(item.get("name") or "")
                continue
            keep.append(item)
        for i, item in enumerate(keep, start=1):
            item["rank"] = i
        data[key] = keep
    return data, titles, artists


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("channel", nargs="+",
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

    roster = read_lines(ROSTER)
    by_id = read_channels()
    tfields, tracks = read_csv(TRACKS)
    cfields, credits = read_csv(CREDITS)

    plans, errors = [], []
    for token in args.channel:
        lines, ids, err = resolve(token, roster[1:], by_id)
        lines = {i + 1 for i in lines}
        if err:
            errors.append(err)
            continue
        cid = next(iter(ids))
        name, handle = by_id.get(cid, ("", ""))
        rows = [r for r in tracks if r.get("channel_id") == cid]
        active = [r for r in rows if r.get("status", "active") == "active"]
        collabs = [r for r in active
                   if "/" in (r.get("artists") or "")]
        crows = [r for r in (credits or []) if r.get("channel_id") == cid]
        week = None if args.no_ghost else ghost_target()
        payload, titles, ghosts = plan_ghost(week, ids) if week else (None, [], [])
        plans.append({
            "cid": cid, "name": name, "handle": handle, "lines": lines,
            "rows": rows, "active": active, "collabs": collabs,
            "crows": crows, "week": week, "payload": payload,
            "titles": titles, "ghosts": ghosts,
        })

    if errors:
        for err in errors:
            print(f"ERROR {err}")
        print("nothing touched")
        sys.exit(1)

    for p in plans:
        print(f"\n{p['name']} ({p['handle']}) · {p['cid']}")
        print(f"  roster line(s): {len(p['lines'])}")
        print(f"  channel row:    {'yes' if p['cid'] in by_id else 'absent'}")
        print(f"  active track(s): {len(p['active'])} "
              f"of {len(p['rows'])} row(s)")
        if not p["active"] and p["rows"]:
            print("    all rows already retired")
        if p["collabs"]:
            print(f"    {len(p['collabs'])} collab(s) — those videos leave the "
                  f"chart for the partner too")
        if p["crows"] and not args.credits:
            print(f"    {len(p['crows'])} credits.csv row(s) kept — pass "
                  f"--credits to drop them")
        if p["ghosts"] or p["titles"]:
            print(f"    carry-over: {len(p['titles'])} song(s), "
                  f"{len(p['ghosts'])} artist(s) out of {p['week']}")
        if is_office(p["name"]):
            print("    office — dropping it removes the channel, not its roster")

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

    ids = {p["cid"] for p in plans}
    if by_id:
        write_csv(CHANNELS, ["name", "handle", "channel_id", "channel_title",
                             "subscribers", "status"],
                  [r for r in csv.DictReader(open(CHANNELS, newline="",
                                                  encoding="utf-8"))
                   if r.get("channel_id") not in ids])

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

    for p in plans:
        if p["payload"]:
            with open(os.path.join(ARCHIVE, f"{p['week']}.json"), "w",
                      encoding="utf-8") as f:
                json.dump(p["payload"], f, ensure_ascii=False, indent=2)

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
                    "channel_name": p["name"], "song_title": r.get("video_name", ""),
                    "rejected_at": "not_vtuber", "date": today,
                }
        keep = [r for r in rejects.values() if (r.get("date") or "") >= cutoff]
        write_csv(REJECTS, RCOLS,
                  sorted(keep, key=lambda r: (r.get("channel_name") or "",
                                              r.get("date") or "")))

    names = ", ".join(p["name"] for p in plans)
    print(f"\ndropped {len(plans)} channel(s) · {flipped} track(s) retired")
    print(f"next: python sync.py, then python chart.py, then python newest.py")
    print(f"commit message: drop {names} — not a VTuber")


if __name__ == "__main__":
    main()
