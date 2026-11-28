import csv
import os
import sys
import time
from datetime import datetime, timedelta, timezone

from googleapiclient.discovery import build

API_KEY = os.environ.get("YOUTUBE_API_KEY")
if not API_KEY:
    raise SystemExit("missing YOUTUBE_API_KEY")

youtube = build("youtube", "v3", developerKey=API_KEY)

TRACKS = "data/tracks.csv"
OUT = "data/snapshots.csv"
BATCH = 50
TRIES = 4
COLS = ["video_id", "snapshot_at", "view_count", "like_count"]
CHANNELS = "data/channels.csv"
SUBS = "data/subs.csv"
SCOLS = ["channel_id", "read_at", "subscribers"]
AGE_DAYS = 364


def as_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def fetch(chunk):
    for attempt in range(TRIES):
        try:
            return youtube.videos().list(
                part="statistics", id=",".join(chunk)
            ).execute()
        except Exception as e:
            if attempt == TRIES - 1:
                raise
            print(f"  retry {attempt + 1}: {str(e)[:120]}")
            time.sleep(3 * (attempt + 1))


def record_subs(now):
    if not os.path.exists(CHANNELS):
        return 0
    with open(CHANNELS, newline="", encoding="utf-8") as f:
        ids = [r["channel_id"] for r in csv.DictReader(f)
               if r.get("status") == "ok" and r.get("channel_id")]
    if not ids:
        return 0
    os.makedirs("data", exist_ok=True)
    fresh = not os.path.exists(SUBS)
    written = 0
    with open(SUBS, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=SCOLS)
        if fresh:
            w.writeheader()
        for i in range(0, len(ids), BATCH):
            try:
                resp = youtube.channels().list(
                    part="statistics", id=",".join(ids[i:i + BATCH])
                ).execute()
            except Exception as e:
                print(f"  subs batch {i // BATCH} failed: {str(e)[:120]}")
                continue
            for item in resp.get("items", []):
                w.writerow({
                    "channel_id": item["id"],
                    "read_at": now,
                    "subscribers": as_int(item.get("statistics", {}).get("subscriberCount")),
                })
                written += 1
            time.sleep(0.3)
    return written

def age_out(today):
    """Retire tracks past the 52-week window so they stop being measured."""
    if not os.path.exists(TRACKS):
        return 0
    cutoff = (today - timedelta(days=AGE_DAYS)).isoformat()
    with open(TRACKS, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames
        rows = list(reader)
    retired = 0
    for row in rows:
        if row.get("status", "active") != "active":
            continue
        pub = (row.get("published_at") or "")[:10]
        if len(pub) == 10 and pub < cutoff:
            row["status"] = "recurrent"
            retired += 1
    if retired:
        tmp = TRACKS + ".tmp"
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)
        os.replace(tmp, TRACKS)
    return retired


def main():
    if not os.path.exists(TRACKS):
        print("no tracks.csv")
        return

    retired = age_out(datetime.now(timezone.utc).date())
    if retired:
        print(f"aged out {retired} track(s) past {AGE_DAYS} days")

    with open(TRACKS, newline="", encoding="utf-8") as f:
        ids = [
            r["video_id"] for r in csv.DictReader(f)
            if r.get("status", "active") == "active" and r.get("video_id")
        ]

    print(f"{len(ids)} track(s) to snapshot")
    os.makedirs("data", exist_ok=True)
    fresh = not os.path.exists(OUT)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    written = 0
    failed = 0

    with open(OUT, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        if fresh:
            w.writeheader()

        for i in range(0, len(ids), BATCH):
            chunk = ids[i:i + BATCH]
            try:
                resp = fetch(chunk)
            except Exception as e:
                failed += 1
                print(f"batch {i // BATCH} failed: {str(e)[:160]}")
                continue

            for item in resp.get("items", []):
                stats = item.get("statistics", {})
                w.writerow({
                    "video_id": item["id"],
                    "snapshot_at": now,
                    "view_count": as_int(stats.get("viewCount", 0)),
                    "like_count": as_int(stats.get("likeCount", 0)),
                })
                written += 1
            time.sleep(0.3)

    print(f"wrote {written} snapshot row(s), {failed} batch(es) failed")
    if written == 0:
        print("nothing written")
        sys.exit(1)


if __name__ == "__main__":
    main()
