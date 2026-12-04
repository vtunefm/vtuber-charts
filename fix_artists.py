import argparse
import csv
import os
import re

CHANNELS = "data/channels.csv"
CREDITS = "data/credits.csv"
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
CH_PREFIX_RE = re.compile(r"^.*?(?:ch[.。]|ch\s)\s*", re.I)
CH_SUFFIX_RE = re.compile(r"[\s.。]*ch[.。]?\s*$", re.I)
TRAIL_RE = re.compile(r"[\s\-–—・!！:：。]+$")
NONWORD_RE = re.compile(r"[^\w\s]+")
CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff66-\uff9f]+")

STOP_WORDS = {
    "ch", "chan", "san", "kun", "sama", "ちゃん", "さん", "くん", "様",
    "vtuber", "channel", "official", "所属", "チャンネル", "ちゃんねる", "公式",
}

# Orgs, branches and units whose members are always named separately in the
# same title, or which never appear in a title at all. A tag from this list
# would hand a share to one arbitrary member, so it is dropped. Prefix-matched
# on the flattened key, so "ホロライブ所属", "hololive english" and
# "にじさんじカゲプロ" are all covered.
AGENCY_WORDS = {
    "nijisanji", "にじさんじ", "hololive", "holostars", "regloss",
    "flow glow", "holox", "chromashift", "advent", "justice",
    "holojustice", "vspo", "v-dere", "v4mirai", "svp", "aegis-link",
    "izigenia", "cosmia", "ephemira", "cozycazt", "takara live",
    "first stage production", "whicker butler", "reverie", "pandavva",
    "vfleet", "v2v", "gynoid", "arp", "promisu", "iriam", "stellive",
    "phase connect", "idol corp", "prism project", "kamitsubaki",
    "neo-porte", "rilise", "aogiri high school", "akavirtual",
    "ホロライブ", "ホロスターズ", "期生",
}
AGENCY_FLAT = tuple(w.replace(" ", "").replace("-", "") for w in AGENCY_WORDS)


def _norm(s):
    return " ".join(NONWORD_RE.sub(" ", (s or "").lower()).split())


def _ok(v):
    if len(v) >= MIN_NAME:
        return True
    return len(v) >= MIN_NAME_CJK and not re.search(r"[0-9a-z]", v)


def _is_agency(key):
    flat = key.replace(" ", "").replace("-", "")
    return any(flat.startswith(w) for w in AGENCY_FLAT)


def name_variants(text):
    raw = (text or "").lower().strip()
    if not raw:
        return set()
    low = _norm(raw)
    bare = BRACKET_RE.sub(" ", raw)
    cands = set()
    for frag in (raw, low, bare, *SEP_RE.split(raw), *SEP_RE.split(bare)):
        f = frag.strip()
        if not f:
            continue
        cands.add(f)
        cands.add(CH_PREFIX_RE.sub("", f).strip())
        cands.add(CH_SUFFIX_RE.sub("", f).strip())
    for tok in low.split():
        if CJK_RE.search(tok):
            cands.add(tok)
    out = set()
    for c in cands:
        c = TRAIL_RE.sub("", _norm(c))
        if c and _ok(c):
            out.add(c)
    for run in CJK_RE.findall(low):
        if len(run) >= MIN_NAME_CJK:
            out.add(run)
    return {v for v in out if v not in STOP_WORDS}


def load_index(channels):
    """key -> set(channel_id), plus channel_id -> display name.

    Derived keys come from the roster. credits.csv adds the spellings a
    channel title cannot produce and the people who will never hold a roster
    row (graduated, retired, label-side).
    """
    index, names = {}, {}
    for ch in channels:
        cid = ch["channel_id"]
        names[cid] = ch["name"]
        for source in (ch["name"], ch.get("channel_title")):
            for key in name_variants(source):
                if _is_agency(key):
                    continue
                index.setdefault(key, set()).add(cid)
    if os.path.exists(CREDITS):
        with open(CREDITS, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                alias = (row.get("alias") or "").strip()
                cid = (row.get("channel_id") or "").strip()
                name = (row.get("name") or "").strip()
                if not alias or not cid or not name:
                    continue
                names.setdefault(cid, name)
                for key in name_variants(alias):
                    if _is_agency(key):
                        continue
                    index.setdefault(key, set()).add(cid)
    else:
        print("no credits.csv — index is roster-only")
    return index, names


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


def _cjk_find(key, low):
    """Short CJK keys need a boundary, or アソビ matches inside キケンナアソビ."""
    i = low.find(key)
    while i >= 0:
        before = low[i - 1] if i else " "
        j = i + len(key)
        after = low[j] if j < len(low) else " "
        if not CJK_RE.match(before) and not CJK_RE.match(after):
            return i
        i = low.find(key, i + 1)
    return -1


def _find(key, low):
    if key.isascii():
        return _ascii_find(key, low)
    if len(key) < MIN_NAME:
        return _cjk_find(key, low)
    return low.find(key)


def partners(title, uploader_id, index, names):
    low = _norm(title)
    hits = []
    for key, ids in index.items():
        ids = {i for i in ids if i != uploader_id}
        if not ids or len(ids) > GROUP_MAX:
            continue
        pos = _find(key, low)
        if pos < 0:
            continue
        hits.append((pos, pos + len(key), ids))
    hits.sort(key=lambda h: h[1] - h[0], reverse=True)
    kept = []
    for start, end, ids in hits:
        if any(s <= start and end <= e and (e - s) > (end - start)
               for s, e, _ in kept):
            continue
        kept.append((start, end, ids))
    out = []
    seen = set()
    for _, _, ids in kept:
        for cid in sorted(ids, key=lambda i: names.get(i, "")):
            name = names.get(cid)
            if not name or cid in seen:
                continue
            seen.add(cid)
            out.append((name, len(ids) > 1))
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

    index, names = load_index(roster)
    print(f"{len(index)} title alias(es) · {len(names)} channel(s) · "
          f"org tags excluded")

    tracks = read_tracks()
    changes = 0
    for row in tracks:
        owner = row.get("artist_name") or ""
        title = row.get("video_name") or row.get("music_name") or ""
        current = [a.strip() for a in (row.get("artists") or "").split("/") if a.strip()]
        base = [owner] if (args.rebuild and owner) else current
        found = partners(title, row.get("channel_id") or "", index, names)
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
