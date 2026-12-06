# Ingest ledger and rotation — built and run

Status: code committed 2026-12-03/04. The daily `recent` pass and the `all`
sweep have both run; the newest feed resumed on 12-04. Read this whole file
before touching anything.

## Why

Three separate defects, one symptom: the newest feed stopped at 2026-11-23
and never resumed.

1. **Rejected videos were never recorded.** `ingest.py` dropped shorts,
   over-length videos and unclassifiable titles with a bare `continue`. The
   only exclusion set was `known`, built from `tracks.csv`, so anything
   rejected came back on the next run and was rejected again. A shorts-only
   channel cost up to 120 `videos.list` calls per run, every run, and
   produced zero tracks. `The Wildcard Club` is the reference case.
2. **Metadata was fetched one video at a time.** `fetch_meta([vid])` inside
   the per-video loop. `videos.list` takes 50 IDs, so this was a 50x
   overspend.
3. **The probe order never rotated.** `channels.sort(key=counts)` is a
   stable sort with no rotation. Channels below the deadline line were never
   probed on any run, so their new songs could never be discovered. `--tier
   recent` also excluded channels holding zero tracks, so a newly rostered
   artist was invisible to the daily job until the Sunday sweep.

Quota was the visible failure (403 at `snapshot.py` batch 0, mid `add.yml`)
but not the cause. See `docs/STATE.md` for the quota arithmetic.

## Classifier: type is a label, not a gate

**Settled 2026-12-04.** `classify()` returns `cover`, `original`, or empty.
Empty never rejects. The `type != "unknown"` gate is gone from `chart.py`
and `snapshot.py`.

The duration window was already doing the real filtering — non-songs are
overwhelmingly shorts or streams, and both are outside 120–420s. The
classifier only ever decided *inside* the window, and everything it got
wrong was a false reject, concentrated in bare Japanese titles that carry no
marker at all. Keyword matching cannot fix those.

Costs, both accepted: some 2–7 minute clips and highlight reels will enter
the chart, but `MIN_GAIN = 1` and gain ranking keep them off it. The
Original/Cover award split has no data source until the classifier improves;
the awards are unbuilt so nothing is blocked.

## The music gate

**Landed 2026-12-06.** Dropping the type gate was right but it left duration
as the only filter, and non-music walked in — an anime short hit #2 on 472k
views and five of seven "Today's Releases" were clips and vlogs. `type` still
does not gate. `musicgate.py` does, and it answers a different question: is
this a song at all.

Ordered, and the order is the point:

1. Strong marker (cover, カバー, 歌ってみた, kover, MV, オリジナル, feat) —
   keep, absolute. This outranks rule 2, so `【original anime MV】` survives
   `アニメ`.
2. Non-music marker (雑談, 開封, 食べ比べ, Vlog, 切り抜き, ASMR, アニメ, …) —
   reject.
3. Weak positive (version tag, roster or uploader name in the title) — keep.
4. Nothing — reject.

Rule 3 is what keeps bare ASCII song titles alive: `『TAKO∞TAKOVER』 -
Ninomae Ina'nis` carries the artist's name and no other marker anywhere.
Offices are excluded from the index, because an office in a title is a source
tag, not a self-credit. Offices still count when they are the uploader.

Called from `ingest.py` (rejects with `not_music`), `chart.py`, `snapshot.py`
and `newest.py`. `prune.py` applies it to the backlog. Four call sites, one
implementation — never re-inline the regexes.

`rejects.csv` now carries `short`, `long`, `meta_fail` and `not_music`. Rows
with `rejected_at == "unknown"` are ignored on read and dropped on write, so
the file self-cleans and the ~100 existing `unknown` rows stop suppressing
real songs. The same rows already in `tracks.csv` become eligible on the next
chart build with no re-ingest.

## What changed

| File | Change |
|---|---|
| `ytmeta.py` | `fetch_meta` raises `QuotaExceeded` instead of swallowing it. Adds `reason_of`. |
| `ingest.py` | Ledger read/write with 365-day prune; `PROBE` 5 / `PROBE_MAX` 120; batched metadata (50/call); rotation sort via `probe_log.csv`; `recent` tier includes zero-track channels; coverage report and 90% floor warning; quota handled cleanly; `classify()` returns empty instead of `unknown`; `is_music()` gate with `not_music` reason. |
| `musicgate.py` | New. The one eligibility predicate, plus `is_office`, `name_variants`, `load_variants`. |
| `chart.py` | `type != "unknown"` removed from the eligible filter; gate added. `OFFICE_TAGS` and `is_office` now imported. |
| `snapshot.py` | Same gate removal and gate addition in `eligible_ids`. Exits 0 when quota is hit and nothing was written. |
| `newest.py` | Dead `type != "unknown"` check replaced with the gate. |
| `prune.py` | New. Applies the gate to `tracks.csv`, ledgers `not_music`, rewrites. Dry run by default. |
| `reset.py` | Keeps `rejects.csv` and `probe_log.csv`. |
| `.github/workflows/ingest.yml` | Crons moved to 08:15 daily / 08:45 Sunday, after the 08:00 UTC reset. Deadline resolves by tier (20 / 60). Ingest step is `continue-on-error` so partial work still commits. |
| `.github/workflows/prune.yml` | New. `write` input, dry run by default, rebuilds chart and newest on commit. |

New data files, both created automatically:

- `data/rejects.csv` — `video_id, channel_id, channel_name, song_title,
  rejected_at, date`. Sorted by channel name then date. Pruned at 365 days
  on every write. **Committed, never edit except to delete a row.**
- `data/probe_log.csv` — `channel_id, last_probed_at`. Rotation clock.
  **Committed, never edit.**

`MAX_ADD` still caps accepted rows per run at 4000. It does not bound
metadata calls — probe depth and `PER_CHANNEL` do.

## Run procedure

Run from the Actions tab, not the CLI. Mobile web is fine: Actions → Ingest
Approved Channels → Run workflow → tier `all`.

1. Take a copy of `data/tracks.csv` before the first run.
2. Run with tier `all`. Expect the 60-minute deadline to be hit. **Not a
   failure** — the run is building the ledger.
3. Re-run until `coverage:` reads 100% and `rejects:` stops climbing.
4. Read the summary. `quota hit: True` is clean. `failed` above 10% is not.
5. Open `data/rejects.csv` and scan for false rejections. `short` rows are
   the ones most likely to be real songs stuck behind the missing short-form
   path. `not_music` rows are the gate's work — check those too, especially
   bare Japanese titles.
6. Once coverage is 100%, leave the crons alone.

### After any gate change

Run Prune Non-Music from the Actions tab with `write` unchecked, read the
sample, then re-run with `write` checked. A regex edit applies to tomorrow's
ingest and not to today's file, so the dry run is the only thing standing
between a rule change and a silent backlog.

## Acceptance

- `coverage:` reaches 100% across re-runs.
- `rejects:` holds steady between runs.
- `The Wildcard Club` appears in `rejects.csv` once and stops consuming
  quota.
- `newest.json` picks up releases after 2026-11-23. **Confirmed working
  12-04** — five entries dated that day.
- Daily runs show `quota hit: False` and finish inside 20 minutes.
- `not_music` rejects hold: no anime short, vlog or ASMR sample on the chart
  or the newest feed.

## Rollback

`git revert`. `rejects.csv` and `probe_log.csv` are inert if left behind —
nothing outside `ingest.py` reads them. Reverting the gate alone leaves
`not_music` rows in `rejects.csv` that will keep their videos out; delete
those rows if you want the videos re-examined.

## Open risks

- **The gate false-rejects.** Its name signal reads `credits.csv`, which
  covers six ID-branch members and the graduates only. A bare kanji song
  title by an unaliased member falls to `unmarked` and is pruned. Watch the
  `unmarked` count in the dry run; the real repair is the missing kanji alias
  block, not softening the gate.
- **`歌枠` / `歌配信` are in the strong set**, so clipped singing streams pass.
  They are music but the sloppiest thing that gets through. Demoting them to
  weak is undecided.
- Removing the type gate admits some non-song video in the 2–7 minute
  window. Accepted for now; watch the chart for junk and revisit if it
  climbs.
- Coverage 100% is only reachable because the roster fits in repeated runs.
  If it outgrows the deadline, `COVERAGE_FLOOR` fires every run and needs
  raising with it.
- The short-form path still does not exist. Every `short` reject is
  permanent until it does, and that includes real short covers.

## Folding into STATE.md

When the gate and the sweep have both held for a week:

- Move `rejects.csv` and `probe_log.csv` into Data files. Both are already
  there; confirm the reason lists match.
- Add a settled decision for the rotation order, the ledger, and the gate
  precedence ladder. The gate is already settled; fold the rest the same way.
- Rewrite open item 3 to cover classification quality for the awards, not
  eligibility. Already done — keep it that way.
- Add `musicgate.py`, `prune.py` and `prune.yml` to Files and Workflows.
  Already done.
- Add a worklog entry, then delete this file's entries from the worklog.
