import argparse
import csv
import os
import re
import sys
import time
from collections import Counter

import yt_dlp

from ytmeta import fetch_meta

CHANNELS = "data/channels.csv"
ALIASES = "data/aliases.csv"
TRACKS = "data/tracks.csv"
TCOLS = [
    "video_id", "video_name", "music_name", "artist_name", "channel_name",
    "channel_key", "channel_id", "artists", "offices", "published_at",
    "duration_sec", "type", "is_short", "is_long", "first_stat_date",
    "latest_views", "latest_likes", "discovered_via", "first_seen", "status",
]
MAX_ADD = 4000
PER_CHANNEL = 40
PROBE = 120
MIN_DURATION = 120
MAX_DURATION = 420
MIN_NAME = 4
FLUSH_EVERY = 50
SOCKET_TIMEOUT = 20
FAIL_RATIO = 0.10

# Cover markers first — they win over everything. Then original markers.
# Then neutral markers, which admit a video without deciding its type.
COVER_RE = re.compile(
    r"\bcover|カバー|歌ってみた|歌枠|歌配信|\bcovered by", re.I
)
ORIG_RE = re.compile(
    r"\boriginal|オリジナル|書き下ろし|\bmv\b|【mv】|\bofficial video"
    r"|\bmusic video|\blyric video|\bdebut song|\bost\b",
    re.I,
)
NEUTRAL_RE = re.compile(r"\bft\.?\b|\bfeat\b|\bver\.?\b|\bversion\b", re.I)


def classify(title, channel):
    low = title or ""
    if COVER_RE.search(low):
        return "cover"
    if ORIG_RE.search(low):
        return "original"
    if NEUTRAL_RE.search(low):
        return "original"
    if channel and "- topic" in channel.lower():
        return "original"
    return "unknown"


def uploads(channel_id):
    url = f"https://www.youtube.com/channel/{channel_id}/videos"
    opts = {
        "extract_flat": True,
        "quiet": True,
        "playlistend": PROBE,
        "socket_timeout": SOCKET_TIMEOUT,
        "retries": 3,
        "extractor_retries": 2,
        "ignoreerrors": True,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        print(f"  channel failed {channel_id}: {str(e)[:100]}")
        return None
    return [e["id"] for e in ((info or {}).get("entries") or []) if e and e.get("id")]


def read_tracks():
    if not os.path.exists(TRACKS):
        return []
    with open(TRACKS, newline="", encoding="utf-8") as f:
        return [{k: r.get(k, "") for k in TCOLS} for r in csv.DictReader(f)]


def write_tracks(rows):
    os.makedirs("data", exist_ok=True)
    tmp = TRACKS + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=TCOLS)
        w.writeheader()
        for row in rows:
            w.writerow({k: row.get(k, "") for k in TCOLS})
    os.replace(tmp, TRACKS)


def load_name_index(channels):
    """Every spelling we accept in a title -> canonical English name."""
    index = {}
    for ch in channels:
        for source in (ch["name"], ch.get("channel_title")):
            key = (source or "").strip().lower()
            if len(key) >= MIN_NAME:
                index.setdefault(key, ch["name"])
    if os.path.exists(ALIASES):
        with open(ALIASES, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                jp = (row.get("japanese") or "").strip().lower()
                en = (row.get("english") or "").strip()
                if jp and en and len(jp) >= MIN_NAME:
                    index.setdefault(jp, en)
    return index


def partners(title, uploader, index):
    low = (title or "").lower()
    found = []
    for key, name in index.items():
        if name == uploader or name in found:
            continue
        if key in low:
            found.append(name)
    return found


def select(channels, tier, tracks):
    """recent = channels that already hold tracks; all = whole roster."""
    if tier == "all":
        return channels
    holding = {r.get("channel_id") for r in tracks if r.get("channel_id")}
    return [c for c in channels if c["channel_id"] in holding]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tier", choices=("recent", "all"), default="recent")
    ap.add_argument(
        "--deadline", type=int, default=0,
        help="soft wall-clock budget in minutes; 0 disables",
    )
    args = ap.parse_args()

    if not os.path.exists(CHANNELS):
        print("no channels.csv — run sync.py first")
        return

    with open(CHANNELS, newline="", encoding="utf-8") as f:
        roster = [
            r for r in csv.DictReader(f)
            if r.get("status") == "ok" and r.get("channel_id")
        ]

    index = load_name_index(roster)
    tracks = read_tracks()
    known = {r["video_id"] for r in tracks}

    channels = select(roster, args.tier, tracks)
    counts = Counter(r.get("channel_id") or "" for r in tracks)
    channels.sort(key=lambda r: counts.get(r["channel_id"], 0))
    print(f"tier={args.tier}: {len(channels)} of {len(roster)} channel(s), "
          f"least-covered first, {len(index)} title alias(es)")

    if not channels:
        print("nothing eligible for this tier")
        return

    deadline = time.monotonic() + args.deadline * 60 if args.deadline else None
    added = checked = failed = stopped = 0
    seen = set()
    dropped_short = dropped_long = dropped_type = 0

    for ch in channels:
        if added >= MAX_ADD:
            print("hit MAX_ADD, stopping")
            stopped = 1
            break
        if deadline and time.monotonic() > deadline:
            print(f"deadline {args.deadline}m reached, stopping")
            stopped = 1
            break

        cid = ch["channel_id"]
        if cid in seen:
            continue
        seen.add(cid)
        checked += 1

        vids = uploads(cid)
        if vids is None:
            failed += 1
        else:
            vids = [v for v in vids if v not in known]
            if vids:
                print(f"{ch['name']}: {len(vids)} unseen")

        got = 0
        for vid in vids or []:
            if added >= MAX_ADD or got >= PER_CHANNEL:
                break
            info = (fetch_meta([vid]) or {}).get(vid)
            if not info:
                continue
            dur = info["duration"]
            if dur and dur < MIN_DURATION:
                dropped_short += 1
                continue
            if dur > MAX_DURATION:
                dropped_long += 1
                continue

            title = info["title"]
            kind = classify(title, info["channel"])
            if kind == "unknown":
                dropped_type += 1
                continue

            extra = partners(title, ch["name"], index)
            credits = "/".join([ch["name"]] + extra)
            tracks.append({
                "video_id": vid,
                "video_name": title,
                "music_name": title,
                "artist_name": ch["name"],
                "channel_name": info["channel"] or ch.get("channel_title", ""),
                "channel_key": ch.get("channel_title", ""),
                "channel_id": cid,
                "artists": credits,
                "offices": "",
                "published_at": info["published"],
                "duration_sec": dur,
                "type": kind,
                "is_short": str("#shorts" in title.lower() or 0 < dur <= MIN_DURATION),
                "is_long": str(dur > MAX_DURATION),
                "first_stat_date": "",
                "latest_views": info["views"],
                "latest_likes": info["likes"],
                "discovered_via": f"roster:{ch['name']}",
                "first_seen": time.strftime("%Y-%m-%d"),
                "status": "active",
            })
            known.add(vid)
            added += 1
            got += 1

        if got:
            print(f"  +{got}")
        if checked % FLUSH_EVERY == 0:
            write_tracks(tracks)
            print(f"-- flushed at {checked} channel(s), {len(tracks)} tracks")

    write_tracks(tracks)
    print(f"done. {len(tracks)} tracks (+{added}) across {checked} channel(s)")
    print(f"failed: {failed}, stopped early: {bool(stopped)}")
    print(f"dropped: {dropped_short} under {MIN_DURATION}s, "
          f"{dropped_long} over {MAX_DURATION}s, {dropped_type} unclassifiable")

    if checked and failed / checked > FAIL_RATIO:
        print(f"FAIL: {failed}/{checked} channels errored "
              f"(> {FAIL_RATIO:.0%})")
        sys.exit(1)


if __name__ == "__main__":
    main()
