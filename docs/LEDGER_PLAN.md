# Ingest ledger and rotation — built, not yet run

Status: code committed 2026-12-03, **unverified**. Nothing has executed.
First sweep is pending. Read this whole file before touching anything.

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

## What changed

| File | Change |
|---|---|
| `ytmeta.py` | `fetch_meta` raises `QuotaExceeded` instead of swallowing it. Adds `reason_of`. |
| `ingest.py` | Ledger read/write with 365-day prune; `PROBE` 5 / `PROBE_MAX` 120; batched metadata (50/call); rotation sort via `probe_log.csv`; `recent` tier now includes zero-track channels; coverage report and 90% floor warning; quota handled cleanly. |
| `snapshot.py` | Exits 0 when quota is hit and nothing was written, instead of failing the run. |
| `reset.py` | Keeps `rejects.csv` and `probe_log.csv`. |
| `.github/workflows/ingest.yml` | Crons moved to 08:15 daily / 08:45 Sunday, after the 08:00 UTC reset. Deadline resolves by tier (20 / 60). Ingest step is `continue-on-error` so partial work still commits. |

New data files, both created automatically:

- `data/rejects.csv` — `video_id, channel_id, channel_name, song_title,
  rejected_at, date`. `rejected_at` is `short` / `long` / `unknown` /
  `meta_fail`. Sorted by channel name then date. Pruned at 365 days on
  every write. **Committed, never edit except to delete a row.**
- `data/probe_log.csv` — `channel_id, last_probed_at`. Rotation clock.
  **Committed, never edit.**

`MAX_ADD` still caps accepted rows per run at 4000. It no longer bounds
metadata calls — the probe depth and `PER_CHANNEL` do.

## Run procedure

Run from the Actions tab, not the CLI. Mobile web is fine: Actions →
Ingest Approved Channels → Run workflow → tier `all`.

1. Take a copy of `data/tracks.csv` before the first run.
2. Run with tier `all`. Expect the 60-minute deadline to be hit. Expect
   low coverage and a large `dropped` count. **Neither is a failure** —
   the run is building the ledger.
3. Re-run until `coverage:` reads 100% and `rejects:` stops climbing
   between runs.
4. Read the summary lines. `quota hit: True` is clean. `failed` above 10%
   is not.
5. Open `data/rejects.csv` and scan for false rejections. `unknown` is the
   weak classifier and that is where they will sit. Delete any row that is
   plainly a real song, then re-run ingest on that channel with tier
   `all` so the deep probe re-examines it.
6. Only once coverage is 100% and the list is clean, leave the crons alone.

## Acceptance

- `coverage:` reaches 100% across re-runs.
- `rejects:` holds steady between runs (not climbing).
- `The Wildcard Club` appears in `rejects.csv` once and stops consuming
  quota.
- `newest.json` picks up releases after 2026-11-23.
- Daily runs show `quota hit: False` and finish well inside 20 minutes.

## Rollback

`git revert` the commit. `rejects.csv` and `probe_log.csv` are inert if
left behind — nothing outside `ingest.py` reads them. `snapshot.py`'s
exit-code change is independent and safe to keep.

## Open risks

- **Unverified.** No run has happened. The batching path in particular has
  not been exercised against a live channel.
- `unknown` false rejects are the expected failure mode. Mitigated by
  review, not by code. Widening `classify()` is still open item 3 in
  `STATE.md`.
- Coverage 100% is only reachable because the roster fits in repeated
  runs. If the roster grows past what the deadline covers per week,
  `COVERAGE_FLOOR` will fire every run and the floor needs raising with
  it.

## Folding into STATE.md

When the first sweep is clean:

- Move `rejects.csv` and `probe_log.csv` into the Data files section.
- Update the `ingest.py` row and the `ingest.yml` row in the Workflows
  table.
- Add a settled decision for the rotation order and the ledger, with the
  reason.
- Add `aliases.csv` to the ledger's known-set once open item 1 lands.
- Add a worklog entry, then delete this file's entry from the worklog.
