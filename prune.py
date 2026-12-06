"""Apply the music gate to tracks.csv and ledger what it drops.

Dry run by default. `--write` moves matching active rows into rejects.csv with
reason `not_music` so ingest never re-adds them, then rewrites tracks.csv.

Snapshots are left alone. Orphaned readings for pruned ids are harmless — the
chart keys off tracks.csv — they only cost file size.
"""

import argparse
import csv
import os
from datetime import date, timedelta

from musicgate import is_music, load_variants

TRACKS = "data/tracks.csv"
REJECTS = "data/rejects.csv"
RCOLS = ["video_id", "channel_id", "channel_name", "song_title",
         "rejected_at", "date"]
PRUNE_DAYS = 365
SAMPLE = 20
WARN_RATIO = 0.15


def read_rejects():
    if not os.path.exists(REJECTS):
        return {}
    with open(REJECTS, newline="", encoding="utf-8") as f:
        return {r["video_id"]: r for r in csv.DictReader(f)
                if r.get("video_id")}


def write_rejects(rejects):
    cutoff = (date.today() - timedelta(days=PRUNE_DAYS)).isoformat()
    keep = [r for r in rejects.values() if (r.get("date") or "") >= cutoff]
    os.makedirs("data", exist_ok=True)
    tmp = REJECTS + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=RCOLS)
        w.writeheader()
        for row in sorted(keep, key=lambda r: (r.get("channel_name") or "",
                                               r.get("date") or "")):
            w.writerow({k: row.get(k, "") for k in RCOLS})
    os.replace(tmp, REJECTS)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="commit the prune")
    ap.add_argument("--limit", type=int, default=SAMPLE,
                    help="sample rows to print")
    args = ap.parse_args()

    if not os.path.exists(TRACKS):
        print("no tracks.csv")
        return

    with open(TRACKS, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames
        rows = list(reader)

    variants = load_variants()
    keep_rows, drop, reasons = [], [], {}
    for row in rows:
        if row.get("status", "active") != "active":
            keep_rows.append(row)
            continue
        keep, why = is_music(
            row.get("music_name") or row.get("video_name"),
            row.get("artist_name") or "",
            variants,
        )
        if keep:
            keep_rows.append(row)
            continue
        drop.append(row)
        reasons[why] = reasons.get(why, 0) + 1

    active = sum(1 for r in rows if r.get("status", "active") == "active")
    print(f"{len(rows)} row(s) · {active} active · {len(variants)} name variant(s)")
    print(f"drop {len(drop)} · keep {len(keep_rows)}")
    for why, n in sorted(reasons.items()):
        print(f"  {why}: {n}")
    for row in drop[:args.limit]:
        title = (row.get("video_name") or "")[:78]
        print(f"  - {row.get('channel_name')} — {title}")

    if active and len(drop) / active > WARN_RATIO:
        print(f"WARN: dropping {len(drop) / active:.0%} of active rows "
              f"(> {WARN_RATIO:.0%}) — read the sample before committing")

    if not args.write:
        print("dry run — pass --write to commit")
        return
    if not drop:
        print("nothing to prune")
        return

    today = date.today().isoformat()
    rejects = read_rejects()
    for row in drop:
        vid = row.get("video_id")
        if not vid or vid in rejects:
            continue
        rejects[vid] = {
            "video_id": vid,
            "channel_id": row.get("channel_id", ""),
            "channel_name": row.get("channel_name", ""),
            "song_title": row.get("video_name", ""),
            "rejected_at": "not_music",
            "date": today,
        }
    write_rejects(rejects)

    tmp = TRACKS + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(keep_rows)
    os.replace(tmp, TRACKS)

    print(f"pruned {len(drop)} row(s) · rejects now {len(rejects)}")
    print("next: run chart.py and newest.py")


if __name__ == "__main__":
    main()
