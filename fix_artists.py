import argparse
import csv
import os
import re

CHANNELS = "data/channels.csv"
ALIASES = "data/aliases.csv"
TRACKS = "data/tracks.csv"
MIN_NAME = 4

TCOLS = [
    "video_id", "video_name", "music_name", "artist_name", "channel_name",
    "channel_key", "channel_id", "artists", "offices", "published_at",
    "duration_sec", "type", "is_short", "is_long", "first_stat_date",
    "latest_views", "latest_likes", "discovered_via", "first_seen", "status",
]

BRACKET_RE = re.compile(r"【[^】]*】|\([^)]*\)|\[[^\]]*\]|（[^）]*）")
SEP_RE = re.compile(r"[/|‐–—!！:：・]")
CH_PREFIX_RE = re.compile(r"^.*?\bch\.?\s+", re.I)
CH_SUFFIX_RE = re.compile(r"\s*ch\.?\s*$", re.I)
TRAIL_RE = re.compile(r"[\s\-–—・!！:：]+$")


def name_variants(text):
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


def load_name_index(channels):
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


def read_tracks():
    if not os.path.exists(TRACKS):
        return []
    with open(TRACKS, newline="", encoding="utf-8") as f:
        return [{k: r.get(k, "") for k in TCOLS} for r in csv.DictReader(f)]


def write_tracks(rows):
    tmp = TRACKS + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=TCOLS)
        w.writeheader()
        for row in rows:
            w.writerow({k: row.get(k, "") for k in TCOLS})
    os.replace(tmp, TRACKS)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true",
                    help="apply the changes; without it this is a dry run")
    args = ap.parse_args()

    if not os.path.exists(CHANNELS):
        print("no channels.csv — run sync.py first")
        return

    with open(CHANNELS, newline="", encoding="utf-8") as f:
        roster = [r for r in csv.DictReader(f)
                  if r.get("status") == "ok" and r.get("channel_id")]

    index = load_name_index(roster)
    print(f"{len(index)} title alias(es)")

    tracks = read_tracks()
    changes = 0
    for row in tracks:
        owner = row.get("artist_name") or ""
        title = row.get("video_name") or row.get("music_name") or ""
        current = [a.strip() for a in (row.get("artists") or "").split("/") if a.strip()]
        extra = [n for n in partners(title, owner, index) if n not in current]
        if not extra:
            continue
        changes += 1
        print(f"{row['video_id']} · {' / '.join(current)} -> {' / '.join(current + extra)}")
        print(f"    {title[:90]}")
        row["artists"] = "/".join(current + extra)

    print(f"\n{changes} of {len(tracks)} row(s) would gain a credit")
    if args.write and changes:
        write_tracks(tracks)
        print("written to data/tracks.csv")
    elif changes:
        print("dry run — re-run with --write to apply")


if __name__ == "__main__":
    main()
