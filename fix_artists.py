import argparse
import csv
import os
import re

CHANNELS = "data/channels.csv"
ALIASES = "data/aliases.csv"
TRACKS = "data/tracks.csv"
MIN_NAME = 4
MIN_NAME_CJK = 2
GROUP_MAX = 6

TCOLS = [
    "video_id", "video_name", "music_name", "artist_name", "channel_name",
    "channel_key", "channel_id", "artists", "offices", "published_at",
    "duration_sec", "type", "is_short", "is_long", "first_stat_date",
    "latest_views", "latest_likes", "discovered_via", "first_seen", "status",
]

BRACKET_RE = re.compile(r"【[^】]*】|\([^)]*\)|\[[^\]]*\]|（[^）]*）")
SEP_RE = re.compile(r"[./|‐–—\-!！:：・、，,＆&×+]")
WORD_SEP_RE = re.compile(r"\b(?:feat|ft|with|and|vs)\b\.?", re.I)
CH_PREFIX_RE = re.compile(r"^.*?ch[.。]\s*", re.I)
CH_SUFFIX_RE = re.compile(r"[\s.。]*ch[.。]?\s*$", re.I)
TRAIL_RE = re.compile(r"[\s\-–—・!！:：。]+$")

STOP_WORDS = {
    "ch", "chan", "san", "kun", "sama", "ちゃん", "さん", "くん", "様",
    "vtuber", "channel", "official",
}

# Agencies, branches and units. These are groups, not people: a title that
# only says "hololive" or "nijisanji en" must not attribute a member, so
# these are dropped from the index. Matched by prefix so branch suffixes
# ("hololiveid", "hololive english -advent-", "nijisanji en") are covered.
AGENCY_WORDS = {
    "nijisanji", "hololive", "holostars", "regloss", "flow glow",
    "chromashift", "advent", "justice", "holojustice", "vspo",
    "phase connect", "idol corp", "prism project", "kamitsubaki",
    "neo-porte", "rilise", "aogiri high school", "akavirtual",
}
AGENCY_FLAT = tuple(w.replace(" ", "") for w in AGENCY_WORDS)


def _ok(v):
    if len(v) >= MIN_NAME:
        return True
    return len(v) >= MIN_NAME_CJK and not re.search(r"[0-9a-z]", v)


def _is_agency(key):
    flat = key.replace(" ", "")
    return any(flat.startswith(w) for w in AGENCY_FLAT)


def name_variants(text):
    low = (text or "").lower()
    if not low:
        return set()
    stripped = WORD_SEP_RE.sub(" / ", BRACKET_RE.sub(" ", low))
    out = set()
    for frag in [low, stripped, *SEP_RE.split(stripped)]:
        f = TRAIL_RE.sub("", frag.strip())
        if not f:
            continue
        for cand in (f, CH_PREFIX_RE.sub("", f).strip(),
                     CH_SUFFIX_RE.sub("", f).strip()):
            c = TRAIL_RE.sub("", cand)
            if c and _ok(c):
                out.add(c)
    return {v for v in out if v not in STOP_WORDS}


def load_name_index(channels):
    index = {}
    for ch in channels:
        for source in (ch["name"], ch.get("channel_title")):
            for key in name_variants(source):
                if _is_agency(key):
                    continue
                index.setdefault(key, set()).add(ch["name"])
    if os.path.exists(ALIASES):
        with open(ALIASES, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                jp = (row.get("japanese") or "").strip()
                en = (row.get("english") or "").strip()
                if not jp or not en:
                    continue
                for key in name_variants(jp):
                    if _is_agency(key):
                        continue
                    index.setdefault(key, set()).add(en)
    return index


def _ascii_find(key, low):
    i = low.find(key)
    while i >= 0:
        before = low[i - 1] if i else " "
        j = i + len(key)
        after = low[j] if j < len(low) else " "
        if not before.isalnum() and not after.isalnum():
            return i
        i = low.find(key, i + 1)
    return -1


def partners(title, uploader, index):
    low = (title or "").lower()
    hits = []
    for key, names in index.items():
        names = {n for n in names if n != uploader}
        if not names or len(names) > GROUP_MAX:
            continue
        pos = _ascii_find(key, low) if key.isascii() else low.find(key)
        if pos < 0:
            continue
        hits.append((pos, pos + len(key), names))
    hits.sort(key=lambda h: h[1] - h[0], reverse=True)
    kept = []
    for start, end, names in hits:
        if any(s <= start and end <= e and (e - s) > (end - start)
               for s, e, _ in kept):
            continue
        kept.append((start, end, names))
    out = []
    seen = set()
    for _, _, names in kept:
        for n in sorted(names):
            if n in seen:
                continue
            seen.add(n)
            out.append((n, len(names) > 1))
    return out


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
    ap.add_argument("--rebuild", action="store_true",
                    help="recompute artists from scratch instead of appending")
    args = ap.parse_args()

    if not os.path.exists(CHANNELS):
        print("no channels.csv — run sync.py first")
        return

    with open(CHANNELS, newline="", encoding="utf-8") as f:
        roster = [r for r in csv.DictReader(f)
                  if r.get("status") == "ok" and r.get("channel_id")]

    index = load_name_index(roster)
    print(f"{len(index)} title alias(es), agency tags excluded")

    tracks = read_tracks()
    changes = 0
    for row in tracks:
        owner = row.get("artist_name") or ""
        title = row.get("video_name") or row.get("music_name") or ""
        current = [a.strip() for a in (row.get("artists") or "").split("/") if a.strip()]
        base = [owner] if (args.rebuild and owner) else current
        found = partners(title, owner, index)
        marks = {n: g for n, g in found}
        extra = [n for n, _ in found if n not in base]
        new = "/".join(base + extra)
        if new == (row.get("artists") or ""):
            continue
        changes += 1
        shown = [f"{n}*" if marks.get(n) else n for n in extra]
        print(f"{row['video_id']} · {' / '.join(current)} -> {' / '.join(base + shown)}")
        print(f"    {title[:90]}")
        row["artists"] = new

    print(f"\n{changes} of {len(tracks)} row(s) changed")
    if args.write and changes:
        write_tracks(tracks)
        print("written to data/tracks.csv")
    elif changes:
        print("dry run — re-run with --write to apply")


if __name__ == "__main__":
    main()
