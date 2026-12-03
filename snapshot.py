import csv
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

API_KEY = os.environ.get("YOUTUBE_API_KEY")
if not API_KEY:
    raise SystemExit("missing YOUTUBE_API_KEY")

youtube = build("youtube", "v3", developerKey=API_KEY)

TRACKS = "data/tracks.csv"
OUT = "data/snapshots.csv"
CHANNELS = "data/channels.csv"
SUBS = "data/subs.csv"
MISSES = "data/snapshot_misses.json"

BATCH = 50
TRIES = 4
FAIL_RATIO = 0.10
AGE_DAYS = 364
MISS_LIMIT = 3
MIN_DURATION = 120
MAX_DURATION = 420
THROTTLE_WAIT = 30
PACE = 0.5

COLS = ["video_id", "snapshot_at", "view_count", "like_count"]
SCOLS = ["channel_id", "read_at", "subscribers"]


class QuotaExceeded(Exception):
    pass


def to_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def reason_of(err):
    try:
        return err.error_details[0]["reason"]
    except (AttributeError, IndexError, KeyError, TypeError):
        return ""


def is_quota(err):
    return reason_of(err) == "quotaExceeded"


def fetch(chunk):
    """videos().list with quota-aware retries.

    Daily quota exhaustion is terminal for the run; per-100s throttling is
    transient, so back off hard and try again.
    """
    for attempt in range(TRIES):
        try:
            return youtube.videos().list(
                part="statistics", id=",".join(chunk)
            ).execute()
        except HttpError as e:
            if is_quota(e):
                raise QuotaExceeded(str(e)[:120])
            if attempt == TRIES - 1:
                raise
            wait = THROTTLE_WAIT * (attempt + 1)
            print(f"  throttled ({reason_of(e) or 'http'}), {wait}s")
            time.sleep(wait)


def read_rows():
    if not os.path.exists(TRACKS):
        return None, []
    with open(TRACKS, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames
        rows = list(reader)
    return fields, rows


def write_rows(fields, rows):
    if not fields or not rows:
        return
    os.makedirs("data", exist_ok=True)
    tmp = TRACKS + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, TRACKS)


def age_out(rows, today):
    """Retire tracks past the 52-week window so they stop being measured."""
    cutoff = (today - timedelta(days=AGE_DAYS)).isoformat()
    retired = 0
    for row in rows:
        if row.get("status", "active") != "active":
            continue
        pub = (row.get("published_at") or "")[:10]
        if len(pub) == 10 and pub < cutoff:
            row["status"] = "recurrent"
            retired += 1
    return retired


def load_misses():
    try:
        with open(MISSES, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_misses(misses):
    os.makedirs("data", exist_ok=True)
    tmp = MISSES + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(misses, f, indent=2, sort_keys=True)
    os.replace(tmp, MISSES)


def eligible_ids(rows):
    """Same gate chart.py applies, so we don't spend quota on ineligible rows."""
    out = []
    for row in rows:
        if row.get("status", "active") != "active":
            continue
        if row.get("is_short") == "True" or row.get("is_long") == "True":
            continue
        if row.get("type") == "unknown":
            continue
        dur = to_int(row.get("duration_sec"))
        if dur and not (MIN_DURATION <= dur <= MAX_DURATION):
            continue
        vid = row.get("video_id")
        if vid:
            out.append(vid)
    return out


def record_subs(now):
    """Append subscriber counts. Best-effort; never fails the run."""
    if not os.path.exists(CHANNELS):
        return 0
    with open(CHANNELS, newline="", encoding="utf-8") as f:
        ids = [r["channel_id"] for r in csv.DictReader(f)
               if r.get("status") == "ok" and r.get("channel_id")]
    if not ids:
        return 0
    os.makedirs("data", exist_ok=True)
    fresh = not os.path.exists(SUBS) or os.path.getsize(SUBS) == 0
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
            except HttpError as e:
                print(f"  subs batch {i // BATCH} failed: {str(e)[:100]}")
                if is_quota(e):
                    print("  subs stopped on quota")
                    break
                continue
            for item in resp.get("items", []):
                w.writerow({
                    "channel_id": item["id"],
                    "read_at": now,
                    "subscribers": to_int(
                        item.get("statistics", {}).get("subscriberCount")
                    ),
                })
                written += 1
            time.sleep(PACE)
    return written


def main():
    fields, rows = read_rows()
    if fields is None:
        print("no tracks.csv")
        return

    today = datetime.now(timezone.utc).date()
    retired = age_out(rows, today)
    if retired:
        write_rows(fields, rows)
        print(f"aged out {retired} track(s) past {AGE_DAYS} days")

    ids = eligible_ids(rows)
    if not ids:
        print("no eligible track(s) to snapshot")
        return

    print(f"{len(ids)} track(s) to snapshot")
    os.makedirs("data", exist_ok=True)
    fresh = not os.path.exists(OUT)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    written = 0
    failed = 0
    quota_hit = False
    seen = {}
    covered = set()

    with open(OUT, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        if fresh:
            w.writeheader()

        for i in range(0, len(ids), BATCH):
            chunk = ids[i:i + BATCH]
            try:
                resp = fetch(chunk)
            except QuotaExceeded as e:
                print(f"quota exhausted at batch {i // BATCH}: {e}")
                quota_hit = True
                break
            except Exception as e:
                failed += 1
                print(f"batch {i // BATCH} failed: {str(e)[:160]}")
                continue

            # The batch answered, so a missing ID here means the video is gone.
            covered.update(chunk)

            for item in resp.get("items", []):
                stats = item.get("statistics", {})
                views = stats.get("viewCount")
                if views is None:
                    continue
                likes = to_int(stats.get("likeCount", 0))
                w.writerow({
                    "video_id": item["id"],
                    "snapshot_at": now,
                    "view_count": to_int(views),
                    "like_count": likes,
                })
                seen[item["id"]] = (to_int(views), likes)
                written += 1
            time.sleep(PACE)

    print(f"wrote {written} snapshot row(s), {failed} batch(es) failed")

    # Refresh tracks.csv: latest stats for what answered, retire repeat no-shows.
    # Misses only count inside batches that actually returned.
    misses = load_misses()
    gone = 0
    for row in rows:
        vid = row.get("video_id")
        if not vid or row.get("status", "active") != "active":
            continue
        hit = seen.get(vid)
        if hit:
            row["latest_views"] = str(hit[0])
            row["latest_likes"] = str(hit[1])
            misses.pop(vid, None)
            continue
        if vid in covered:
            misses[vid] = misses.get(vid, 0) + 1
            if misses[vid] >= MISS_LIMIT:
                row["status"] = "gone"
                misses.pop(vid, None)
                gone += 1
    if gone:
        print(f"retired {gone} track(s) missing {MISS_LIMIT}+ runs")
    write_rows(fields, rows)
    save_misses(misses)

    if quota_hit:
        print("stopped early on quota; partial snapshot kept")
        if written == 0:
            print("nothing written — quota exhausted before any read; not a failure")
            return
    else:
        subs = record_subs(now)
        if subs:
            print(f"recorded {subs} subscriber reading(s)")

    batches = max(1, len(ids) // BATCH)
    if failed / batches > FAIL_RATIO:
        print(f"WARN: {failed}/{batches} batch(es) failed")

    if written == 0:
        print("nothing written")
        sys.exit(1)


if __name__ == "__main__":
    main()
