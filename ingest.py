import argparse
import csv
import os
import re
import sys
import time
from collections import Counter
from datetime import date, timedelta

import yt_dlp

from ytmeta import QuotaExceeded, fetch_meta

CHANNELS = "data/channels.csv"
ALIASES = "data/aliases.csv"
TRACKS = "data/tracks.csv"
REJECTS = "data/rejects.csv"
PROBE_LOG = "data/probe_log.csv"
TCOLS = [
    "video_id", "video_name", "music_name", "artist_name", "channel_name",
    "channel_key", "channel_id", "artists", "offices", "published_at",
    "duration_sec", "type", "is_short", "is_long", "first_stat_date",
    "latest_views", "latest_likes", "discovered_via", "first_seen", "status",
]
RCOLS = ["video_id", "channel_id", "channel_name", "song_title",
         "rejected_at", "date"]
PCOLS = ["channel_id", "last_probed_at"]

MAX_ADD = 4000
PER_CHANNEL = 40
PROBE = 5
PROBE_MAX = 120
BATCH = 50
MIN_DURATION = 120
MAX_DURATION = 420
MIN_NAME = 4
FLUSH_EVERY = 50
SOCKET_TIMEOUT = 20
FAIL_RATIO = 0.10
PRUNE_DAYS = 365
COVERAGE_FLOOR = 0.90

COVER_RE = re.compile(
    r"\bcover|カバー|歌ってみた|歌枠|歌配信|\bcovered by", re.I
)
ORIG_RE = re.compile(
    r"\boriginal|オリジナル|書き下ろし|\bmv\b|【mv】|\bofficial video"
    r"|\bmusic video|\blyric video|\bdebut song|\bost\b"
    r"|\bofficial live video|\bofficial audio|\bofficial mv",
    re.I,
)
NEUTRAL_RE = re.compile(r"\bft\.?\b|\bfeat\b|\bver\.?\b|\bversion\b", re.I)

# Title furniture that gets in the way of matching a name inside a channel title.
BRACKET_RE = re.compile(r"【[^】]*】|\([^)]*\)|\[[^\]]*\]|（[^）]*）")
SEP_RE = re.compile(r"[/|‐–—!！:：・]")
CH_PREFIX_RE = re.compile(r"^.*?\bch\.?\s+", re.I)
CH_SUFFIX_RE = re.compile(r"\s*ch\.?\s*$", re.I)
TRAIL_RE = re.compile(r"[\s\-–—・!！:：]+$")
COLLAB_RE = re.compile(r"[×＆&＋]|\bfeat\b|\bft\b|(?<=\s)/(?=\s)", re.I)


def classify(title, channel):
    """Label only. Empty never rejects — the duration window is the gate."""
    low = title or ""
    if COVER_RE.search(low):
        return "cover"
    if ORIG_RE.search(low):
        return "original"
    if NEUTRAL_RE.search(low):
        return "original"
    if channel and "- topic" in channel.lower():
        return "original"
    return ""


def name_variants(text):
    """Every usable spelling of a name, with channel-title furniture stripped.

    Channel titles look like `Mela Ch. 熱千めら‐ アソビ★まわり隊!`. Indexing that
    whole string as one containment key almost never matches a video title, so
    brackets, separators and the `Ch.` prefix come off first.
    """
    low = (text or "").lower()
    if not low:
        return set()
    stripped = BRACKET_RE.sub(" ", low)
    out = set()
    for frag in [low, stripped, *SEP_RE.split(stripped)]:
        f = TRAIL_RE.sub("", frag.strip())
        if not f:
            continue
        out.add(f)
        out.add(CH_PREFIX_RE.sub("", f).strip())
        out.add(CH_SUFFIX_RE.sub("", f).strip())
    return {v for v in out if len(v) >= MIN_NAME}


def uploads(channel_id, limit):
    url = f"https://www.youtube.com/channel/{channel_id}/videos"
    opts = {
        "extract_flat": True,
        "quiet": True,
        "playlistend": limit,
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


def read_rejects():
    """Unknown-reason rows are ignored — they no longer gate anything."""
    if not os.path.exists(REJECTS):
        return {}
    with open(REJECTS, newline="", encoding="utf-8") as f:
        return {r["video_id"]: r for r in csv.DictReader(f)
                if r.get("video_id") and r.get("rejected_at") != "unknown"}


def write_rejects(rejects):
    """Prune by age and drop retired unknown rows on every write."""
    cutoff = (date.today() - timedelta(days=PRUNE_DAYS)).isoformat()
    keep = [r for r in rejects.values()
            if (r.get("date") or "") >= cutoff
            and r.get("rejected_at") != "unknown"]
    os.makedirs("data", exist_ok=True)
    tmp = REJECTS + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=RCOLS)
        w.writeheader()
        for row in sorted(keep, key=lambda r: (r.get("channel_name") or "",
                                               r.get("date") or "")):
            w.writerow({k: row.get(k, "") for k in RCOLS})
    os.replace(tmp, REJECTS)


def read_probe_log():
    if not os.path.exists(PROBE_LOG):
        return {}
    with open(PROBE_LOG, newline="", encoding="utf-8") as f:
        return {r["channel_id"]: r["last_probed_at"]
                for r in csv.DictReader(f) if r.get("channel_id")}


def write_probe_log(log):
    os.makedirs("data", exist_ok=True)
    tmp = PROBE_LOG + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=PCOLS)
        w.writeheader()
        for cid in sorted(log):
            w.writerow({"channel_id": cid, "last_probed_at": log[cid]})
    os.replace(tmp, PROBE_LOG)


def load_name_index(channels):
    """Every accepted spelling of every roster name -> canonical English name."""
    index = {}
    for ch in channels:
        for source in (ch["name"], ch.get("channel_title")):
            for key in name_variants(source):
                index.setdefault(key, ch["name"])
    if os.path.exists(ALIASES):
        with open(ALIASES, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                jp = (row.get("japanese") or "").strip()
                en = (row.get("english") or "").strip()
                if not jp or not en:
                    continue
                for key in name_variants(jp):
                    index.setdefault(key, en)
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
    """recent = channels holding tracks, plus any channel holding none."""
    if tier == "all":
        return channels
    holding = {r.get("channel_id") for r in tracks if r.get("channel_id")}
    counts = Counter(r.get("channel_id") or "" for r in tracks)
    return [c for c in channels
            if c["channel_id"] in holding or counts.get(c["channel_id"], 0) == 0]


def order(channels, tracks, log):
    """Never-probed first, then oldest probe, then least-covered."""
    counts = Counter(r.get("channel_id") or "" for r in tracks)
    channels.sort(key=lambda c: (
        0 if counts.get(c["channel_id"], 0) == 0 else 1,
        log.get(c["channel_id"]) or "",
        counts.get(c["channel_id"], 0),
    ))


def reject(rejects, vid, ch, title, reason, today):
    if vid in rejects:
        return
    rejects[vid] = {
        "video_id": vid,
        "channel_id": ch["channel_id"],
        "channel_name": ch["name"],
        "song_title": title or "",
        "rejected_at": reason,
        "date": today,
    }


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
    rejects = read_rejects()
    log = read_probe_log()
    known = {r["video_id"] for r in tracks} | set(rejects)
    today = date.today().isoformat()

    channels = select(roster, args.tier, tracks)
    order(channels, tracks, log)
    print(f"tier={args.tier}: {len(channels)} of {len(roster)} channel(s), "
          f"oldest-probe first, {len(known)} known id(s), "
          f"{len(rejects)} rejection(s), {len(index)} title alias(es)")

    if not channels:
        print("nothing eligible for this tier")
        return

    depth = PROBE_MAX if args.tier == "all" else PROBE
    deadline = time.monotonic() + args.deadline * 60 if args.deadline else None
    added = checked = failed = stopped = quota_hit = undetected = 0
    seen = set()
    dropped_short = dropped_long = dropped_meta = 0

    try:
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

            vids = uploads(cid, depth)
            if vids is None:
                failed += 1
                vids = []
            else:
                log[cid] = today
                vids = [v for v in vids if v not in known]
                if vids:
                    print(f"{ch['name']}: {len(vids)} unseen")

            batch = vids[:BATCH]
            meta = fetch_meta(batch) if batch else {}
            got = 0
            for vid in batch:
                info = meta.get(vid)
                if not info:
                    dropped_meta += 1
                    reject(rejects, vid, ch, "", "meta_fail", today)
                    known.add(vid)
                    continue

                dur = info["duration"]
                title = info["title"]
                if dur and dur < MIN_DURATION:
                    dropped_short += 1
                    reject(rejects, vid, ch, title, "short", today)
                    known.add(vid)
                    continue
                if dur > MAX_DURATION:
                    dropped_long += 1
                    reject(rejects, vid, ch, title, "long", today)
                    known.add(vid)
                    continue

                if got >= PER_CHANNEL or added >= MAX_ADD:
                    continue

                kind = classify(title, info["channel"])
                extra = partners(title, ch["name"], index)
                if not extra and COLLAB_RE.search(title):
                    undetected += 1
                    print(f"  ? collab not credited: {ch['name']} — {title[:80]}")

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
                    "is_short": str("#shorts" in title.lower()),
                    "is_long": str(dur > MAX_DURATION),
                    "first_stat_date": "",
                    "latest_views": info["views"],
                    "latest_likes": info["likes"],
                    "discovered_via": f"roster:{ch['name']}",
                    "first_seen": today,
                    "status": "active",
                })
                rejects.pop(vid, None)
                known.add(vid)
                added += 1
                got += 1

            if got:
                print(f"  +{got}")
            if checked % FLUSH_EVERY == 0:
                write_tracks(tracks)
                write_rejects(rejects)
                write_probe_log(log)
                print(f"-- flushed at {checked} channel(s), {len(tracks)} tracks")
    except QuotaExceeded as e:
        quota_hit = 1
        print(f"quota exhausted after {checked} channel(s): {e}")

    write_tracks(tracks)
    write_rejects(rejects)
    write_probe_log(log)

    oldest = min((v for v in log.values() if v), default="—")
    coverage = checked / len(roster) if roster else 0
    print(f"done. {len(tracks)} tracks (+{added}) across {checked} channel(s)")
    print(f"failed: {failed}, stopped early: {bool(stopped)}, quota hit: {bool(quota_hit)}")
    print(f"dropped: {dropped_short} short, {dropped_long} long, "
          f"{dropped_meta} no metadata")
    print(f"rejects: {len(rejects)} held")
    print(f"collabs not credited: {undetected}")
    print(f"coverage: {checked}/{len(roster)} ({coverage:.0%}) · oldest probe {oldest}")

    if coverage < COVERAGE_FLOOR and not quota_hit:
        print(f"WARN: coverage below {COVERAGE_FLOOR:.0%} — widen the deadline")

    if checked and failed / checked > FAIL_RATIO:
        print(f"FAIL: {failed}/{checked} channels errored (> {FAIL_RATIO:.0%})")
        sys.exit(1)


if __name__ == "__main__":
    main()                    "video_id": vid,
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
                    "is_short": str("#shorts" in title.lower()),
                    "is_long": str(dur > MAX_DURATION),
                    "first_stat_date": "",
                    "latest_views": info["views"],
                    "latest_likes": info["likes"],
                    "discovered_via": f"roster:{ch['name']}",
                    "first_seen": today,
                    "status": "active",
                })
                rejects.pop(vid, None)
                known.add(vid)
                added += 1
                got += 1

            if got:
                print(f"  +{got}")
            if checked % FLUSH_EVERY == 0:
                write_tracks(tracks)
                write_rejects(rejects)
                write_probe_log(log)
                print(f"-- flushed at {checked} channel(s), {len(tracks)} tracks")
    except QuotaExceeded as e:
        quota_hit = 1
        print(f"quota exhausted after {checked} channel(s): {e}")

    write_tracks(tracks)
    write_rejects(rejects)
    write_probe_log(log)

    oldest = min((v for v in log.values() if v), default="—")
    coverage = checked / len(roster) if roster else 0
    print(f"done. {len(tracks)} tracks (+{added}) across {checked} channel(s)")
    print(f"failed: {failed}, stopped early: {bool(stopped)}, quota hit: {bool(quota_hit)}")
    print(f"dropped: {dropped_short} short, {dropped_long} long, "
          f"{dropped_meta} no metadata")
    print(f"rejects: {len(rejects)} held")
    print(f"coverage: {checked}/{len(roster)} ({coverage:.0%}) · oldest probe {oldest}")

    if coverage < COVERAGE_FLOOR and not quota_hit:
        print(f"WARN: coverage below {COVERAGE_FLOOR:.0%} — widen the deadline")

    if checked and failed / checked > FAIL_RATIO:
        print(f"FAIL: {failed}/{checked} channels errored (> {FAIL_RATIO:.0%})")
        sys.exit(1)


if __name__ == "__main__":
    main() or added >= MAX_ADD:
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
                    "first_seen": today,
                    "status": "active",
                })
                rejects.pop(vid, None)
                known.add(vid)
                added += 1
                got += 1

            if got:
                print(f"  +{got}")
            if checked % FLUSH_EVERY == 0:
                write_tracks(tracks)
                write_rejects(rejects)
                write_probe_log(log)
                print(f"-- flushed at {checked} channel(s), {len(tracks)} tracks")
    except QuotaExceeded as e:
        quota_hit = 1
        print(f"quota exhausted after {checked} channel(s): {e}")

    write_tracks(tracks)
    pruned = write_rejects(rejects)
    write_probe_log(log)

    oldest = min((v for v in log.values() if v), default="—")
    coverage = checked / len(roster) if roster else 0
    print(f"done. {len(tracks)} tracks (+{added}) across {checked} channel(s)")
    print(f"failed: {failed}, stopped early: {bool(stopped)}, quota hit: {bool(quota_hit)}")
    print(f"dropped: {dropped_short} short, {dropped_long} long, "
          f"{dropped_type} unclassifiable, {dropped_meta} no metadata")
    print(f"rejects: {len(rejects)} held, {pruned} pruned past {PRUNE_DAYS}d")
    print(f"coverage: {checked}/{len(roster)} ({coverage:.0%}) · oldest probe {oldest}")

    if coverage < COVERAGE_FLOOR and not quota_hit:
        print(f"WARN: coverage below {COVERAGE_FLOOR:.0%} — widen the deadline")

    if checked and failed / checked > FAIL_RATIO:
        print(f"FAIL: {failed}/{checked} channels errored (> {FAIL_RATIO:.0%})")
        sys.exit(1)


if __name__ == "__main__":
    main()
