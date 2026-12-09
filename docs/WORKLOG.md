# Worklog

Newest first. One entry per session: what changed, why, what broke, what is next.
Settled entries get folded into `STATE.md` and deleted from here.

---

## 2026-12-09 — Eligible Candidates page

**The panel was closed and silent.** Nothing outside `roster.csv` charts, but
nothing published who is in it, so a VSingers had no way to check whether they
qualified and no way to ask. Built `pages/4_Eligible_Candidates.py`: every
`status: ok` row of `data/channels.csv`, alphabetical, name and channel link
only, with a search box that filters and highlights. Mailto to
vtunefm@gmail.com, subject `Add me to the charts!`, body pre-filled with Name and
YouTube link lines.

**Read `channels.csv`, not `roster.csv`.** A name that has never resolved has no
channel id and therefore no link, so it cannot appear on a name-and-link page.
Only `ok` rows render; `missing` and `blank` drop out. No build step needed —
`sync.py` already rewrites the file every run, so the page tracks the panel for
free.

**Sort is `casefold()`, search matches name and handle.** `9Lana`, `*Namirin`
and the CJK handles all land where the string puts them. Highlight runs
`re.IGNORECASE` over the raw name and escapes each slice, so an `&` cannot break
the markup. Grid is `auto-fill` at 230px, so it collapses to one column on a
phone.

**Also linked `3_Past_Weeks.py`** from the About tab — it had no entry point at
all, which closes that open item.

**Next:** look at the page on a phone at ~700 rows before the mailto goes out.
700 rows in one scroll is the open question, not the layout.

---

## 2026-12-07 — drop_channel, two channels out, sync step dead

**Pulling songs for the show and two channels were not VTubers.** Hatsuboshi
Gakuen is a game, Casella Voxilis a TCG tie-in, and Hatsuboshi held 12 of the
top 100. There was no removal path at all — the gate answers whether something
is a song, not who made it.

**Built `drop_channel.py` and `drop_channel.yml`.** Removal is roster first:
`sync.py` rewrites `channels.csv` from `roster.csv`, so the roster line is the
only durable half and `ingest.py` walks nothing else. `channels.csv` loses its
row immediately so the name, link and avatar stop resolving without waiting for
a sync. Tracks go to `status: gone` rather than being deleted, which keeps the
ids in ingest's `known` set so nothing is re-added and makes a reversal a
one-word edit. The carry-over archive is stripped and reranked, because
`carry_over()` reads it and would otherwise hold both channels at 0 views gained
until Thursday. Dry run by default, `--write` commits, an ambiguous token aborts
before any write.

**Ran it twice: 48 tracks retired for Hatsuboshi, 5 for Casella.** Each lost its
roster and `channels.csv` line. `chart.json` is back to a clean 100/100 with
neither id anywhere; `newest.json` had nothing of theirs. The 2026-12-03 archive
lost 15 songs and 1 artist and was reranked. One Hatsuboshi collab went with it,
as designed.

**Broke on the first attempt.** `drop_channel_rows` pulled the header with
`next(csv.reader(f))` and then handed the same handle to `csv.DictReader`, which
took the first data row as its fieldnames — `ValueError: dict contains fields
not in fieldnames`. It crashed after `roster.csv` had already been rewritten and
before anything else. The step has no `continue-on-error`, so nothing was
committed and the runner's half-written files were discarded. Fixed by taking
`reader.fieldnames` off a live DictReader.

**The Sync roster step did nothing in either run.** `drop.yml` has no
`pip install` and `sync.py` imports `googleapiclient` at module level, so it
dies on import and `continue-on-error` hides it. Evidence: 20–21s runs against a
700-handle sync that cannot finish under 70s from its own sleeps alone, and a
one-line `channels.csv` diff with zero subscriber refresh. The end state is
still right — the roster is already clean and the next real sync rebuilds the
file without them — but the install has to land before this workflow can be
trusted to leave `channels.csv` honest.

**Side effect:** `roster.csv` gained a BOM. `read_lines` and `write_lines` both
use `utf-8-sig` so it round-trips, and `read_roster` skips the header anyway.
Harmless, but the header now diffs as a changed line on every write.

**Still open:** there is no blocklist. `gone` now carries two meanings — vanished
from the API, and deliberately removed — and nothing distinguishes them. A third
status (`dropped`) would. Re-adding a handle brings the channel back but leaves
its tracks `gone`, so a re-add is a two-step. `--ledger` writes `not_vtuber`
rows that survive a reset but also block a clean re-add.

**Next:** add the missing install, then decide whether `gone` stays overloaded or
gets a `dropped` sibling before the next batch.

---

## 2026-12-06 — non-music gate, prune pass, ledger reason

**The 12-04 eligibility change had no negative half.** Dropping the `type`
gate was right, but nothing replaced it, so duration was the only filter left.
Non-music walked straight in: `【アニメ】存在しない祭りを作ろう！` sat at #2 on
472k views, `【開封＆食べ比べ】…` at #11, `【アニメ】ホロぐら…` at #13, and 5 of 7
"Today's Releases" were clips, vlogs and an ASMR sample. `newest.py` still
carried `type != "unknown"`, dead since the value became `""`.

**The missing signal was the artist's own name.** `『TAKO∞TAKOVER』 - Ninomae
Ina'nis` is a song with no marker anywhere in the title. A roster name in the
title is a self-credit, and `name_variants()` already builds those spellings for
partner detection. That let the bare-ASCII question resolve to default-reject:
the songs carry a name, the clips do not.

**Landed `musicgate.py`**, one shared `is_music()` with an ordered ladder:
strong marker wins outright (so `【original anime MV】` beats `アニメ`),
non-music marker rejects, version tag or name-in-title keeps, nothing rejects.
Offices are out of the name index — a trailing office is a source tag, not a
credit — but still count as uploader. `takover`/`kover` added, because
`\bcover` misses the K.

**Wired into all four call sites**: `ingest.py` rejects at discovery with ledger
reason `not_music`, `chart.py` and `snapshot.py` gate eligibility, `newest.py`
drops the dead check. Skipping any one moves the leak rather than closing it.

**`prune.py` built and run** — the missing tool from open item 9. Dry run by
default, `--write` moves matches to `rejects.csv` and rewrites. `prune.yml`
wraps it with a `write` input and rebuilds chart and newest on commit.
`snapshots.csv` deliberately untouched; orphaned readings are harmless.

**Still open:** `歌枠`/`歌配信` sit in the strong set, so clipped singing streams
pass and they are the sloppiest thing that will. The name-in-title weak signal
is only as good as `credits.csv`, which still covers six ID-branch members and
the graduates — bare kanji song titles by unaliased members can now be
rejected, so watch the `unmarked` count. The seven false-positive keys from
12-04 are untouched. `ingest.py` still opens the missing `aliases.csv` rather
than `credits.csv`.

**Next:** decide 歌枠, then the kanji alias block, then re-read the `unmarked`
sample in the prune dry run to see what the gate is eating.

---

## 2026-12-04 — artist credits: three regressions closed, seven false positives opened

**The first sweep over-credited, and every cause was a rule gap, not a typo.**
にじさんじ was left off `AGENCY_WORDS`, so the kanji tag became a three-person
key and ten Ange Katrina rows plus six Derem Kado rows picked up Kisara, Seffyna
and Senri Ayumu. `uproar` and `kmnz` were on the stoplist, so SDLsH3zakpc lost
all three UPROAR members and CXQN1eVmzMA lost KMNZ — the same class as
`floratelier` and `lucid`: both are groups with their own channel whose titles
name the members. `name_variants` split only the raw string, so `leeandlie` was
reachable only from the bracket-stripped form and AmaLee dropped off TEXfmUHtGSQ.

**Fixed and re-run.** にじさんじ added to `AGENCY_WORDS`; Derem survives through
her own デレム and カド keys. `uproar` and `kmnz` removed. Variant fragments now
iterate `(raw, low, bare, *SEP_RE.split(raw), *SEP_RE.split(bare))`.
`data/credits.csv` committed — it had never existed, so every prior run logged
`no credits.csv — index is roster-only`. A Rebuild chart step went into
`fix_artists.yml` between Backfill and Commit, `continue-on-error`, because
`chart.json` predated all three runs and the `PARTNER_WEIGHT` split never
executed at all.

**Verified in b2c70d6.** Ange and Derem rows collapsed to solo on both channels.
UPROAR members back on SDLsH3zakpc, 6LP-o2f2FN4 and I9-vvGNQyoo; KMNZ back on
all five rows. AmaLee back on TEXfmUHtGSQ. Chloe back on all fifteen. Kanata,
Calliope and Suisei landed on their real collaborations. `chart.json`
regenerated inside the same commit — `generated_at` equals the commit timestamp,
so the chart step fires in-run rather than after it.

**What the second sweep opened.** Seven single-word keys now match song titles:
MIRA on p9utBgC01ZE, Cherry Bomb on BfysS3tJ-i4, Requiem on ZkFSQx7wyW4, Femme
Fatale on om-51wRpYI, Achichi Mela on _sfBImlV06Y and T1f-eLYFY8M (matching
"Mela!"), and Amane Kanata on TkgTYu5jFDo ("Haruka **Kanata**") and
40WoArsMQgQ ("Kyoukai no **Kanata**"). Same class as the saki/Yuki/Mizuki
stoplist item.

**Separately, originals are being credited as performers.** Suisei gained 38
tracks and Calliope 14, most of them covers *of* their songs where they do not
sing — `covered by X` and `Orig. X` patterns. Suisei's `video_count` went 15 → 21;
Calliope 9 → 12 and 43 → 31. Needs a call: song-credit model (keep) or gate
aliases to collaborator positions (strip).

**Also found: the alias table covers only the six ID-branch members and the
graduates.** Kanji roster names never match. E1iij_aF74s keeps Ayame and Chloe
while 月ノ美兎, 天宮こころ, 兎咲ミミ and 胡桃のあ vanish; 町田ちま, 戌亥とこ,
ネリッサ・レイヴンクロフト, ときのそら, 本間ひまわり and 八雲べに drop the same way.

**Chart swing to eyeball:** Ange 74 → 52, Derem off the chart entirely, Senri
Ayumu new at 95, Doppio new at 100. Consistent with uploader-full-credit, but the
swing is the fix itself, not drift.

**Still open:** the seven false-positive keys, the kanji alias block, the
originals decision, the two-character CJK particle case (水槽 inside
ミレニアの水槽, SGairMVxiE8), and `ingest.py` still opening the missing
`aliases.csv` instead of `credits.csv`, so fresh rows come in owner-only.

**Next:** one patch covering the stoplist keys and the kanji block, plus whichever
way the originals call goes. Dry run before `--write --rebuild`.

---

## 2026-12-03 — ingest ledger, rotation, batching (built, unrun)

Newest feed frozen at 11-23. Cause was not one bug but three: rejects were
never recorded so they were re-fetched and re-rejected every run; metadata
was fetched one video at a time instead of 50; and the probe order was a
stable sort with no rotation, so the tail of the roster was never reached
on any run. `--tier recent` also excluded zero-track channels, hiding new
additions from the daily job entirely.

Landed a rejection ledger (`data/rejects.csv`, 365-day prune, reason
column), a rotation clock (`data/probe_log.csv`, never-probed then
oldest-probe), bounded probing (5 daily, 120 on `all`), batched metadata,
a `recent` tier that includes zero-track channels, a coverage report with a
90% floor, and a clean quota exit in `ingest.py` and `snapshot.py`. Crons
moved past the 08:00 UTC reset; ingest is `continue-on-error` so partial
work commits.

**Unverified — no run has happened.** Full plan, run procedure, acceptance
criteria and rollback are in `docs/LEDGER_PLAN.md`. Next session: follow it.
`STATE.md` is deliberately untouched until the first sweep is clean.

---

## 2026-11-28 — five-day ingest gap, 52-week age-out, ingest hardening

**A hit song was missing and it was not a filter.** `The Wildcard Club`'s
`Click Flick` should have charted and never appeared. The MV is on **HYBE
LABELS**, not on the artist's own channel, and ingestion only ever walks
`channels.csv` — so there was no code path from the roster to the video. The
artist channel itself is shorts and teasers, all under `MIN_DURATION` or
unclassifiable. The channel had been `status: ok` since 11-22 with zero tracks
the whole time.

**Bigger finding: nothing had been ingested since 11-23.** `ingest.yml` is
`workflow_dispatch` only. `snapshot.yml` is on cron, so the pipeline looked
healthy — snapshots firing, charts rebuilding, bot committing — while the
population sat frozen for five days. The #1 song was 12 days old because nothing
newer existed to compete with it. The 12-day window also means every release
from 11-24 onward is permanently short-changed: gains are snapshot deltas, so an
unseen video's first reading becomes its baseline.

**52-week age-out.** Billboard's recurrent rule was already implemented but keyed
on `weeks_on_chart`, which cannot see catalog age — a 2013 upload added last week
reads as one week old. Added a publication rule: `AGE_DAYS = 364`, retired to
`status: recurrent` by `snapshot.py` before the snapshot read and gated
independently in `chart.py`. Also fixed `weeks_on_chart` to count the current
consecutive streak, so a re-entry starts a new run instead of inheriting a dead
one.

**Ingest hardening.** `uploads()` returns `None` on error so failure is
distinguishable from an empty channel; `socket_timeout` and retries so one hung
channel costs 20s; flush every 50 channels so a kill keeps its work; atomic
writes; exit 1 above a 10% channel-failure ratio; `--deadline` for a clean stop;
`--tier recent|all` so the daily job only touches channels already holding
tracks. Timeout 30 → 90.

**Schedule.** `ingest.yml` now runs daily at 04:00 and full-roster Sundays at
06:00, an hour ahead of the first snapshot slot. It ends with snapshot + chart so
new tracks get a reading immediately. Kept `group: data-commit` — both it and
`snapshot.yml` run `chart.py` and would collide on `chart.json`.

**Also fixed while in there:** hidden `viewCount` no longer writes 0 (it became a
phantom spike on the next delta); `latest_views` / `latest_likes` refresh on
every snapshot instead of freezing at discovery; `record_subs()` is finally
called, which is the `subs.csv` gap; deleted videos retire after three
consecutive no-responses via `snapshot_misses.json`; guarded archive filename
parsing; ties break toward the newer release.

**Still open:** label channels and shorts-only channels both still contribute
nothing (needs `extras.csv` or a label flag, plus a short-form path). No
resurrection path for `recurrent` rows. `aliases.csv` still missing. Offices
still chart — `Hatsuboshi Gakuen` holds 12 of the top 100. Per-artist cap still
unbuilt.

**Next:** `extras.csv` for label-hosted releases, then the per-artist cap.

---

## 2026-11-18 — clean-slate reset, collab split, cleanup audit

(Settled; body folded into `STATE.md`.)
