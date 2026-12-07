"""Daily new-release dump for show prep.

Reads data/tracks.csv — the pipeline's source of truth — and appends every
eligible song published inside the lookback window to data/releases.csv.

The file is a running list, not a snapshot. The video id is the dedupe key, so
a wide window costs nothing: a missed run, a late discovery or a same-day drop
that ingest has not reached yet all land on the next pass.

Columns: published_at, artist, title, duration, url, added_on.
Written UTF-8 with BOM so Excel opens the Japanese titles correctly.

Run by .github/workflows/releases.yml at 20:00 America/New_York.
"""

import argparse
import csv
import os
import re
from datetime import date, datetime, timedelta

from musicgate import is_music, load_variants

TRACKS = "data/tracks.csv"
OUT = "data/releases.csv"
COLS = ["published_at", "artist", "title", "duration", "url", "added_on"]

MIN_DURATION = 120
MAX_DURATION = 420
LOOKBACK_DAYS = 7

JUNK_TAIL_RE = re.compile(r"\s*【[^】]*$")
COVER_TAIL_RE = re.compile(r"\s*(cover|カバー)\s*$", re.I)


def as_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def clean_artist(row):
    raw = (row.get("artists") or "").strip()
    raw = JUNK_TAIL_RE.sub("", COVER_TAIL_RE.sub("", raw))
    parts = [p.strip() for p in raw.split("/") if p.strip()]
    if parts:
        return " / ".join(parts)
    return (row.get("artist_name") or row.get("channel_name") or "").strip()


def clean_title(row):
    return (row.get("music_name") or row.get("video_name") or "").strip()


def mmss(seconds):
    s = as_int(seconds)
    return f"{s // 60}:{s % 60:02d}" if s > 0 else ""


def hour_gate(args):
    """Scheduled runs only. Manual dispatch always proceeds."""
    if args.local_hour is None:
        return True
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        return True
    try:
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo(args.tz))
    except Exception as e:
        print(f"timezone check skipped: {e}")
        return True
    if now.hour < args.local_hour:
        print(f"{now:%H:%M} {args.tz} — before {args.local_hour}:00, next cron slot takes it")
        return False
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=LOOKBACK_DAYS,
                    help="lookback window; dedupe makes a wide window safe")
    ap.add_argument("--since", default=None,
                    help="ISO date floor, overrides --days (one-time backfill)")
    ap.add_argument("--local-hour", type=int, default=None,
                    help="scheduled runs wait until this local hour")
    ap.add_argument("--tz", default="America/New_York")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if not hour_gate(args):
        return

    if not os.path.exists(TRACKS):
        print("no tracks.csv — run ingest first")
        return

    today = date.today()
    floor = args.since or (today - timedelta(days=args.days)).isoformat()

    existing = []
    if os.path.exists(OUT):
        with open(OUT, newline="", encoding="utf-8-sig") as f:
            existing = list(csv.DictReader(f))
    seen = {r["video_id"] for r in existing if r.get("video_id")}

    with open(TRACKS, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    variants = load_variants()
    added = []

    for r in rows:
        vid = (r.get("video_id") or "").strip()
        if not vid or vid in seen:
            continue
        published = (r.get("published_at") or "").strip()[:10]
        if not published or published < floor:
            continue
        if (r.get("status") or "active") != "active":
            continue
        if r.get("is_short") == "True" or r.get("is_long") == "True":
            continue
        dur = as_int(r.get("duration_sec"))
        if dur and not (MIN_DURATION <= dur <= MAX_DURATION):
            continue
        title = clean_title(r)
        keep, _ = is_music(title, r.get("artist_name") or "", variants)
        if not keep:
            continue
        added.append({
            "published_at": published,
            "artist": clean_artist(r),
            "title": title,
            "duration": mmss(dur),
            "url": f"https://www.youtube.com/watch?v={vid}",
            "added_on": today.isoformat(),
        })
        seen.add(vid)

    if not added:
        print(f"nothing new since {floor} — file untouched")
        return

    if args.dry_run:
        print(f"dry run: +{len(added)} would be added (floor {floor})")
        for row in added:
            print(f"  {row['published_at']}  {row['artist']} — {row['title'][:70]}")
        return

    allrows = existing + added
    allrows.sort(key=lambda r: (r.get("artist") or "").lower())
    allrows.sort(key=lambda r: r.get("published_at") or "", reverse=True)

    os.makedirs("data", exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        for row in allrows:
            w.writerow({k: row.get(k, "") for k in COLS})
    os.replace(tmp, OUT)

    print(f"+{len(added)} new release(s) · {len(allrows)} total · floor {floor}")


if __name__ == "__main__":
    main()
