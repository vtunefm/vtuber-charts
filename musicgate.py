"""One gate for "is this a song". Shared by ingest, chart, snapshot, newest, prune.

Precedence is deliberate and ordered:

1. A strong music marker wins outright, so 【original anime MV】 survives even
   though it also says アニメ.
2. A non-music marker rejects.
3. A weak positive keeps: a version tag, or a roster/uploader name in the title.
   The name rule is what rescues bare ASCII song titles like
   『TAKO∞TAKOVER』 - Ninomae Ina'nis, which carry no other marker at all.
4. Nothing at all rejects. Bare unmarked ASCII is the common talk-clip shape.

Offices are excluded from the name index: an office in a title is a source tag,
not a self-credit. They still count when they are the uploader.
"""

import csv
import os
import re

CHANNELS = "data/channels.csv"
CREDITS = "data/credits.csv"

MIN_NAME_ASCII = 4
MIN_NAME_CJK = 2

STRONG_RE = re.compile(
    r"\bcover\b|カバー|歌ってみた|歌枠|歌配信|\bcovered by|\bkover\b|\btakover\b"
    r"|\boriginal\b|オリジナル|書き下ろし|\bmv\b|【mv】|\bofficial video"
    r"|\bmusic video|lyric video|\bdebut song|\bost\b|official live video"
    r"|official audio|official mv|\bfeat\b|\bft\.?\b",
    re.I,
)
ORIG_RE = re.compile(
    r"\boriginal|オリジナル|書き下ろし|\bmv\b|【mv】|\bofficial video"
    r"|\bmusic video|lyric video|\bdebut song|\bost\b"
    r"|\bofficial live video|\bofficial audio|\bofficial mv",
    re.I,
)
COVER_RE = re.compile(r"\bcover|カバー|歌ってみた|歌枠|歌配信|\bcovered by", re.I)
NON_MUSIC_RE = re.compile(
    r"雑談|開封|食べ比べ|爆食|購入品|切り抜き|凸待ち|同時視聴|作業用|朗読"
    r"|asmr|アニメ|\bvlog\b|ぶいろぐ|unboxing|\bhaul\b|tier list|雑学"
    r"|\breact(?:ion)?\b|ゲーム実況",
    re.I,
)
VER_RE = re.compile(r"\bver\.?\b|\bversion\b", re.I)

BRACKET_RE = re.compile(r"【[^】]*】|\([^)]*\)|\[[^\]]*\]|（[^）]*）")
SEP_RE = re.compile(r"[/|‐–—!！:：・]")
CH_PREFIX_RE = re.compile(r"^.*?\bch\.?\s+", re.I)
CH_SUFFIX_RE = re.compile(r"\s*ch\.?\s*$", re.I)
TRAIL_RE = re.compile(r"[\s\-–—・!！:：]+$")

OFFICE_TAGS = {
    "hololive", "hololive en", "hololive id", "hololive dev_is", "holostars",
    "holostars en", "nijisanji", "nijisanji en", "nijisanji id", "nijisanji kr",
    "regloss", "flow glow", "vspo", "vsinger", "aogiri", "neo-porte",
    "phase connect", "idol corp", "prism project", "kizuna ai inc.",
}


def is_office(name):
    return (name or "").strip().lower() in OFFICE_TAGS


def name_variants(text):
    """Every usable spelling of a name, with channel-title furniture stripped."""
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
    return {v for v in out if len(v) >= 2}


def _ascii(text):
    return all(ord(c) < 128 for c in text)


def _contains(hay, needle):
    if _ascii(needle):
        if len(needle) < MIN_NAME_ASCII:
            return False
        pattern = r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])"
        return re.search(pattern, hay) is not None
    if len(needle) < MIN_NAME_CJK:
        return False
    return needle in hay


def load_variants(channels=CHANNELS, credits=CREDITS):
    """Accepted spellings of every roster name, offices excluded."""
    out = set()
    if os.path.exists(channels):
        with open(channels, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row.get("status") != "ok":
                    continue
                name = (row.get("name") or "").strip()
                if not name or is_office(name):
                    continue
                for col in ("name", "channel_title"):
                    out |= name_variants(row.get(col))
    if os.path.exists(credits):
        with open(credits, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                name = (row.get("name") or "").strip()
                if not name or is_office(name):
                    continue
                out |= name_variants(row.get("alias"))
    return out


def is_music(title, uploader="", variants=()):
    """(keep, reason). `reason` is for the ledger and the dry run, not logic."""
    low = (title or "").strip().lower()
    if not low:
        return True, "blank"
    if STRONG_RE.search(low):
        return True, "strong"
    if NON_MUSIC_RE.search(low):
        return False, "nonmusic"
    if VER_RE.search(low):
        return True, "weak"
    hay = BRACKET_RE.sub(" ", low)
    if uploader and _contains(hay, uploader.strip().lower()):
        return True, "weak"
    for variant in variants:
        if _contains(hay, variant):
            return True, "weak"
    return False, "unmarked"
