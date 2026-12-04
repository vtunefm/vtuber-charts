# VTune FM Charts — State of the Build

Last updated: 2026-12-04

Read this before touching anything. It exists so a fresh session does not
re-litigate settled decisions or re-break fixed bugs. Read the repo tree too —
this file says what should be true, the tree says what is. When they disagree,
the tree wins and this file gets fixed.

## What this is

The charts site for VTune FM, a VTuber music radio show. Live at
`vtuber-charts.streamlit.app`, source at `vtunefm/vtuber-charts`.

Three surfaces, per the original brief:

- **Music Top 100** — a Billboard-style weekly chart, Friday–Thursday window.
  The window opens the moment the new chart publishes, so a Friday drop gets the
  whole week.
- **Newest Releases** — one feed capped at 10, bucketed Today / Yesterday with a
  Recent fallback. The original brief called for separate Original and Cover
  feeds; the build has not split them.
- **Artist Top 100** — one entry per artist, deduped, collab gains divided
  between credited artists, avatar and channel link, never a duplicate slot.

The long game is an awards show. The chart is the credibility engine for it.

## Non-negotiables

- Friday–Thursday only, Billboard-style. Not a bug, not negotiable. The boundary
  is the industry release day so late-week drops are not gutted by the reset.
- The panel is curated and roster-driven. Nothing enters the chart that is not
  in `roster.csv`.
- Whole files over fragments. Fragments have landed in the wrong place more
  than once.
- The YouTube API key lives in the `YOUTUBE_API_KEY` GitHub secret. Never ask
  for it and never put it in a file.
- English-facing. Japanese names are secondary, shown as the sub-line.
- No `days_live` field. The gap against YouTube's counter is source lag and is
  already labelled.
- `created_at` and `artist_channels.csv` are capture-only. Nothing ranks or
  filters on them. Do not gate eligibility on either.
- **Ingestion runs daily.** A gap in ingestion freezes the population while
  snapshot keeps the corpse warm and every run stays green. Watch the cron.

## Architecture

vsong is gone. It 404'd every EN track and its retry backoff blew a 30-minute
timeout. Uploads are listed with `yt_dlp`; metadata and view counts come from
the YouTube Data API via `ytmeta.py`.

Data flow:

    roster.csv ──> sync.py ──> channels.csv ──> ingest.py ──> tracks.csv
                                       (status ok)                    │
                                                                      v
                                    snapshot.py (age_out first) ──> snapshots.csv
                                                                      v
                                                                  chart.py
                                                                      │
                                                                      v
                                                    chart.json + archive/<week>.json
                                                                      │
                                                              Streamlit pages

`chart.py` derives gains **only** from deltas between our own snapshots. There
is no external view source. A track needs two snapshots to produce a gain, so
new ingestion is invisible on the chart until the next snapshot lands. This is
why `ingest.yml` ends with a snapshot: a daily ingest that does not immediately
seed a reading leaves its own output dark for up to six hours.

`snapshot.py` retires tracks before reading. Two independent retirements:
publication older than `AGE_DAYS` (364) sets `status: recurrent`; three
consecutive runs with no API response sets `status: gone`. `chart.py` applies
the same age gate independently, because carried-over entries bypass its
eligibility filter.

`ingest.py` writes `artists` as `uploader/partner`, partner names detected by
containment against channel names, titles and `aliases.csv`. `PER_CHANNEL` and
`MAX_ADD` are **per-run** caps and re-runs stack, so a channel swept twice can
carry far more than 40 rows. That is expected.

`ingest.py` probes 5 deep on daily runs and 120 on `all`. Every video examined
is written to `rejects.csv` with a reason, and every channel touched is stamped
in `probe_log.csv` so the next run starts with the oldest probe. Metadata is
fetched 50 IDs per call.

## Files

| File | Role |
|---|---|
| `roster.csv` | Source of truth for the panel. `name` is the English display name, `handle` is the `@handle`. |
| `sync.py` | Resolves each `@handle` through `channels.list?forHandle` into `data/channels.csv` with `status` `ok` / `missing` / `blank`. |
| `artist_channels.py` | Derives one canonical channel per artist from the highest-subscriber `status: ok` row. Never overwrites an existing value, so hand fixes survive. Not called by any workflow and its output is not read. |
| `ingest.py` | Discovery. Pulls uploads for `status: ok` channels via `yt_dlp`, metadata via `ytmeta.py`. `--tier recent` = channels holding tracks plus any holding none, 5 deep; `--tier all` = whole roster, 120 deep. Oldest-probe-first rotation. Ledgered rejects, batched metadata, `MAX_ADD` / `PER_CHANNEL` caps, partners from titles, coverage report, exits 1 above a 10% channel-failure ratio. |
| `ytmeta.py` | Batched `videos.list` metadata. Raises `QuotaExceeded` so callers can stop cleanly. |
| `snapshot.py` | Retires aged and vanished tracks, then records `view_count` per eligible track into `snapshots.csv`, refreshes `latest_views` / `latest_likes` in `tracks.csv`, and appends `subscribers` per channel into `subs.csv`. Exits 0 on quota exhaustion with nothing written. |
| `chart.py` | Builds `chart.json`. Window selection, 52-week age gate, gains, history, artist dedupe, collab split, avatar and channel resolution. Also writes `archive/<week>.json` every run and `history/<week>.json` when a week closes. |
| `newest.py` | Builds the newest feed. |
| `avatars.py` | Backfills blank `channel_id`s, then fetches channel avatars into `avatars.csv`. |
| `playlists.py` | Episode playlist cards. |
| `ui.py` | All rendering and CSS. |
| `app.py`, `pages/*` | Streamlit surfaces. `pages/3_Past_Weeks.py` renders `data/history` and is sidebar-only. |
| `reset.py` | Deletes `tracks.csv`, `chart.json`, `newest.json` and `archive/`. Keeps channels, avatars, snapshots, playlists, aliases, subs, artist_channels, season, rejects and probe_log. |

### Retired, still in the tree, unreferenced

| File | Why it is dead |
|---|---|
| `resolve.py`, `autopick.py`, `resolve.yml` | The candidate-review path. Superseded by `roster.csv` + `sync.py`. |
| `discover.py`, `siblings.py` | Both target `old.vsing.info`. Both write a `tracks.csv` schema that predates `artist_name`, so running either corrupts the current file. |
| `collect.py` | Writes `data/top10.json`, which nothing reads. Also the only `pandas` user. |
| `roster.txt` | Old Japanese name list. `app.py` now counts `roster.csv` for the About panel size, so this is fully dead. |
| `add_vtubers.txt` | Documents the retired resolve → approve → ingest loop. |
| `data/candidates.csv`, `data/roster_state.json`, `data/songs.csv`, `confirmed_exists_no_id.csv`, `needs_sorted.csv` | Resolve-pipeline artifacts. |

## Workflows

| Workflow | Trigger | Notes |
|---|---|---|
| `sync.yml` | manual | Resolves roster handles. Run before any add. Does not derive `artist_channels.csv`. |
| `add.yml` | manual | `sync` → `ingest --tier all --deadline 75` → `avatars` → `snapshot` → `chart` → `newest` → `playlists` → `snapshot`, one job. 90-minute ceiling. Re-walks the whole roster, so one run costs ~5,000 units. Once a day maximum. |
| `ingest.yml` | daily 08:15 UTC (`recent`), Sundays 08:45 UTC (`all`), manual with tier input | After the 08:00 quota reset. Ends with snapshot + chart so new tracks get a reading immediately. 20-minute deadline on `recent`, 60 on `all`. Ingest step is `continue-on-error` so partial work commits. |
| `snapshot.yml` | daily 05:00, 11:00, 17:00, 23:00 UTC + manual | Also rebuilds the chart, so the page tracks each reading |
| `chart.yml` | Sundays 09:00 UTC + manual | |
| `newest.yml` | daily 10:00 UTC + manual | |
| `avatars.yml` | daily 06:00 UTC + manual | Also rebuilds the chart, so pictures cannot drift from `chart.json` |
| `playlists.yml` | daily 11:00 UTC + manual | |
| `reset.yml` | manual | Destructive. Leaves a chart with nothing in it until the next add + snapshot + chart. |

`ingest.yml` runs after the quota reset and ahead of the 11:00 snapshot slot.
Every job shares `concurrency: group: data-commit` and a five-attempt
`git pull --rebase --autostash` retry loop — ingest included, because it also
runs `chart.py` and concurrent runs would conflict on `chart.json`.

## Data files

- `tracks.csv` — the source of truth. Filtering this is how you clean up;
  deleting `chart.json` or `archive/` alone changes nothing.
- `snapshots.csv` — raw `view_count` readings. Never edit.
- `channels.csv` — `name, handle, channel_id, channel_title, created_at,
  subscribers, status`. Only `status: ok` rows are ingested, credited, given
  avatars and linked. Rewritten from `roster.csv` on every `sync.py` run, so
  `created_at` repopulates itself — no backfill script is needed.
- `aliases.csv` — `japanese,english` pairs. **Currently missing from the repo.**
  See open item 1.
- `rejects.csv` — `video_id, channel_id, channel_name, song_title, rejected_at,
  date`. Written by `ingest.py` on every drop. Reasons are `short`, `long`,
  `meta_fail`. Pruned at 365 days on every write. Never edit except to delete a
  row you want re-examined.
- `probe_log.csv` — `channel_id, last_probed_at`. Rotation clock. Never edit.
- `avatars.csv` — `channel_id,avatar`, `s800` profile pictures.
- `subs.csv` — `channel_id, read_at, subscribers`, appended by `snapshot.py`
  four times daily. Append-only, never edit. No backfill, so history exists only
  from the first snapshot after this landed.
- `snapshot_misses.json` — `video_id → consecutive no-response count`. Written by
  `snapshot.py`, cleared on any successful read, retired at 3. Must be committed
  or nothing ever retires.
- `artist_channels.csv` — `name, canonical_channel_id`, one row per artist.
  Derived by `artist_channels.py`; hand-editable, and a hand value is never
  overwritten. Absent from the tree.
- `season.json` — `{"start", "end"}` award-season bounds. Season start is a
  Monday so it lands on a chart-window boundary.
- `chart.json`, `archive/` — build output. Regenerated every run.
- `history/` — frozen Top 10 per closed week. Written once, never rewritten.

### `tracks.csv` status values

- `active` — measured, eligible, chartable.
- `recurrent` — aged past 52 weeks. Still in the file, no longer measured.
  Set by `snapshot.py` `age_out()`.
- `gone` — no API response for three consecutive runs. Set by `snapshot.py`.
  Not resurrected automatically; `ingest.py` keys `known` on `video_id`.

Retirement is one-way by hand only. To revive a row, set `status` back to
`active`.

## Settled decisions

- One combined Billboard. `type` is retained as a column but does not split the
  chart.
- **52-week publication age-out.** Anything published more than 364 days ago is
  retired. This is a *publication* rule, separate from the recurrent rule, and
  exists because `weeks_on_chart` cannot see catalog age — a 2013 upload added
  last week reads as one week old. Enforced in `snapshot.py` and again in
  `chart.py`.
- `choose_window()` falls back to week-to-date with `partial: true` when no
  snapshot lands inside the completed window. Cold start is handled by the
  fallback, not by fabricating data.
- **Collab gain is divided evenly between credited artists.** Two credited
  artists take 0.5 each, four take 0.25. Rules that make the division honest:
  office tags are stripped before the divisor is counted, duplicate credits are
  collapsed first, the divisor floors at 1, `video_count` stays a whole 1 per
  video, and `top_video.views_gained` reports the artist's share rather than the
  raw video figure. The music chart keeps raw gain — the two surfaces are
  deliberately different numbers for the same video.
- **Artist identity keys on `channel_id`, never on the name.** A name-keyed row
  is a fallback and is folded into its id-keyed twin before ranking.
- Artist rows link to the channel, not the video, and show no song title.
- The artist chart aggregates over **all** qualifying songs, not the top 100, so
  a video outside the music chart still feeds its artists' totals.
- **Genre is a constant.** The column carries `vtuber` and nothing else. No
  taxonomy, no lexicon, no classifier. A finer split is a later fill-in.
- **No subscriber tiers.** Award brackets were considered and dropped; raw
  subscriber counts are captured in `subs.csv` for normalisation instead.
- **Recurrent rule, Billboard's.** Below #50 after 20 weeks, #25 after 26, #10
  after 52, #5 after 78. Keeps the chart from calcifying. `weeks_on_chart` counts
  the **current consecutive streak**, so a re-entry starts a new run. Songs only;
  the artist chart has no weeks rule.
- **Ties break toward the newer release.** Two-pass stable sort: publication date
  descending, then gain. Old catalog wins nothing on a tie.
- `MAX_FETCH = 5000` truncates the eligible set in file order and warns when it
  binds.

## Awards — agreed shape, not built

Category set settled 2026-11-19. Nothing here is implemented.

Music: Top Song — Original, Top Song — Cover, Biggest Debut, Longest Run, Most
Weeks at #1, Biggest Climb, Sleeper/Breakout, Most Consistent, Engagement,
Collaboration of the Year, Most Covered Song, Steepest Fall.

Artist: Top Artist of the Year, Rookie of the Year, Comeback of the Year,
Office/Label of the Year.

Rules: nominations derive from data, wins come from a panel or public vote.
One slot per artist per category, non-negotiable. Every award publishes its
metric and window so a disputed result can be audited. Most Improved waits for a
second season. Genre awards wait for a genre column.

## Open items

1. **`data/aliases.csv` is missing.** `reset.py` lists it as a keep-target and
   would print `absent`; `ingest.py` opens it behind an `os.path.exists` guard,
   so partner detection silently loses its non-English half. Rebuild it from the
   `unresolved credit(s)` log line.
2. **Offices still chart.** `is_office()` drops office names as trailing tags,
   but an office is still credited when it is the uploader — FLOW GLOW charts,
   and `Hatsuboshi Gakuen` sits at #1 without being in `OFFICE_TAGS` at all. It
   holds 12 of the top 100. Decide whether offices are excluded outright, moved
   to their own block, or capped per channel.
3. **Classification quality** — `type` is now a label, not a gate (see
   `docs/LEDGER_PLAN.md`), so nothing is excluded for being unreadable. The
   classifier is still weak on bare Japanese titles and returns empty for them.
   That no longer costs eligibility, but it leaves the Original/Cover award
   split without a data source until `classify()` improves.
4. **Catalogue size still decides the artist chart.** Rank is a raw sum, so a
   65-video channel beats a 9-video one on volume alone. A per-artist cap on
   credited videos (best ~12) is agreed in principle, not built.
5. **No resurrection path.** A `recurrent` track cannot re-enter even if it goes
   viral, because nothing measures it. Needs a monthly pass that re-reads
   `recurrent` rows, checks for fresh activity and flips any back to `active`.
6. **Label-hosted MVs are invisible.** Ingestion only walks `channels.csv`, so a
   single released on a label channel is never seen. `Click Flick` (HYBE LABELS,
   1.9M views) never entered. Needs an `extras.csv` manual path, or a `label`
   channel flag with title-matched attribution.
7. **Shorts-only channels contribute nothing.** Every clip fails
   `MIN_DURATION`. `The Wildcard Club` is ledgered now but still produces zero
   tracks, and every real short cover is permanently rejected. Needs a
   short-form path.
8. **`playlists.py`** takes the first `Ep N` match in a 40-item scan instead of
   the highest, and can return duplicate thumbnails.
9. **No `prune.py`.** Removal of non-roster tracks is still done by hand on
   `tracks.csv`.
10. **Stale copy in `app.py`** — the About tab's eligibility line still claims
    an `unknown`-type exclusion. The 500-view floor and the Artist Top 10
    caption are fixed.
11. **`docs/` and the tree disagree** in a few places by design — see the retired
    block. Delete retired files when nothing needs them.
12. **`pages/3_Past_Weeks.py` has no entry point.** It is sidebar-only and
    unlinked from `app.py`.
13. **Season bounds are provisional.** `season.json` reads 2027-01-04 →
    2027-12-31. Confirm the year before award work starts.
14. **`subs.csv` growth.** ~500 rows four times daily, roughly 730k rows a year.
    Second-largest file in `data/` within weeks. Watch the commit size. With the
    age-out in place the snapshot set shrinks, which partly offsets it.
15. **Cosmetic list** — empty. Add to it as it comes up.

## Gotchas

- CSV booleans never equal `True` as strings. `normalize_row()` re-derives flags
  on every load for this reason.
- `st.page_link` throws `StreamlitPageNotFoundError` after a page is added
  because the running app's page registry is stale. Manage app → Reboot.
- A run that prints `0 new candidate(s)` usually means nothing was queued, not
  that nothing matched.
- The 21-day recency filter is gone. The 52-week age-out is a different rule —
  do not re-add the 21-day one.
- YouTube `- Topic` channels classify as `original`. Topic channels are
  acceptable avatars but lose to main channels on subscriber count.
- `type` is a label, not an eligibility gate. `unknown` no longer exists as a
  value; empty means unlabelled. `rejects.csv` ignores any row still carrying
  `rejected_at: unknown`.
- `chart.py` logs `merged N name-only duplicate(s) · M collab(s) split`. If
  `merged` climbs, resolution is regressing. If `M` is 0 on a week with collabs,
  the split is not firing.
- `reset.yml` is destructive and does not re-ingest. After a reset, run Add
  Roster Batch, then Snapshot Views, then Build Weekly Chart — in that order.
  Charting first ranks on flat deltas.
- A reset also drops `archive/`, so every entry comes back `NEW` with no
  movement. It self-corrects once one archive exists.
- `channels.csv` is rewritten from scratch every `sync.py` run. Anything that
  depends on it — `created_at`, `subs.csv`, `artist_channels.csv` — needs `sync`
  to have run first.
- A hidden view count omits `viewCount` from the API response. `snapshot.py`
  skips the row rather than writing 0, because a 0 becomes a phantom spike on
  the next delta.
- `ingest.py` stopping early prints `stopped early: True`. On a `recent` run that
  means the deadline is too tight; raise it.
- The first run after the age-out landed retires most of the catalog. Take a copy
  of `tracks.csv` first and dry-run the count.
- `--tier recent` and `--tier all` select the same roster. They differ only in
  probe depth (5 vs 120) and deadline (20 vs 60). The names are misleading. `status` back to
`active`.

## Settled decisions

- One combined Billboard. `type` is retained as a column but does not split the
  chart.
- **52-week publication age-out.** Anything published more than 364 days ago is
  retired. This is a *publication* rule, separate from the recurrent rule, and
  exists because `weeks_on_chart` cannot see catalog age — a 2013 upload added
  last week reads as one week old. Enforced in `snapshot.py` and again in
  `chart.py`.
- `choose_window()` falls back to week-to-date with `partial: true` when no
  snapshot lands inside the completed window. Cold start is handled by the
  fallback, not by fabricating data.
- **Collab gain is divided evenly between credited artists.** Two credited
  artists take 0.5 each, four take 0.25. Rules that make the division honest:
  office tags are stripped before the divisor is counted, duplicate credits are
  collapsed first, the divisor floors at 1, `video_count` stays a whole 1 per
  video, and `top_video.views_gained` reports the artist's share rather than the
  raw video figure. The music chart keeps raw gain — the two surfaces are
  deliberately different numbers for the same video.
- **Artist identity keys on `channel_id`, never on the name.** A name-keyed row
  is a fallback and is folded into its id-keyed twin before ranking.
- Artist rows link to the channel, not the video, and show no song title.
- The artist chart aggregates over **all** qualifying songs, not the top 100, so
  a video outside the music chart still feeds its artists' totals.
- **Genre is a constant.** The column carries `vtuber` and nothing else. No
  taxonomy, no lexicon, no classifier. A finer split is a later fill-in.
- **No subscriber tiers.** Award brackets were considered and dropped; raw
  subscriber counts are captured in `subs.csv` for normalisation instead.
- **Recurrent rule, Billboard's.** Below #50 after 20 weeks, #25 after 26, #10
  after 52, #5 after 78. Keeps the chart from calcifying. `weeks_on_chart` counts
  the **current consecutive streak**, so a re-entry starts a new run. Songs only;
  the artist chart has no weeks rule.
- **Ties break toward the newer release.** Two-pass stable sort: publication date
  descending, then gain. Old catalog wins nothing on a tie.
- `MAX_FETCH = 5000` truncates the eligible set in file order and warns when it
  binds.

## Awards — agreed shape, not built

Category set settled 2026-11-19. Nothing here is implemented.

Music: Top Song — Original, Top Song — Cover, Biggest Debut, Longest Run, Most
Weeks at #1, Biggest Climb, Sleeper/Breakout, Most Consistent, Engagement,
Collaboration of the Year, Most Covered Song, Steepest Fall.

Artist: Top Artist of the Year, Rookie of the Year, Comeback of the Year,
Office/Label of the Year.

Rules: nominations derive from data, wins come from a panel or public vote.
One slot per artist per category, non-negotiable. Every award publishes its
metric and window so a disputed result can be audited. Most Improved waits for a
second season. Genre awards wait for a genre column.

## Open items

1. **`data/aliases.csv` is missing.** `reset.py` lists it as a keep-target and
   would print `absent`; `ingest.py` opens it behind an `os.path.exists` guard,
   so partner detection silently loses its non-English half. Rebuild it from the
   `unresolved credit(s)` log line.
2. **Offices still chart.** `is_office()` drops office names as trailing tags,
   but an office is still credited when it is the uploader — FLOW GLOW charts,
   and `Hatsuboshi Gakuen` sits at #1 without being in `OFFICE_TAGS` at all. It
   holds 12 of the top 100. Decide whether offices are excluded outright, moved
   to their own block, or capped per channel.
3. **`unknown` type rate** — roughly 25% of tracks land `unknown` and are
   excluded. `classify()` needs widening; it is the single biggest distortion
   against small channels. It also makes a quarter of the catalogue ineligible
   for the two song awards.
4. **Catalogue size still decides the artist chart.** Rank is a raw sum, so a
   65-video channel beats a 9-video one on volume alone. A per-artist cap on
   credited videos (best ~12) is agreed in principle, not built.
5. **No resurrection path.** A `recurrent` track cannot re-enter even if it goes
   viral, because nothing measures it. Needs a monthly pass that re-reads
   `recurrent` rows, checks for fresh activity and flips any back to `active`.
6. **Label-hosted MVs are invisible.** Ingestion only walks `channels.csv`, so a
   single released on a label channel is never seen. `Click Flick` (HYBE LABELS,
   1.9M views) never entered. Needs an `extras.csv` manual path, or a `label`
   channel flag with title-matched attribution.
7. **Shorts-only channels contribute nothing.** Every clip fails `MIN_DURATION`
   or `classify()` returns `unknown`. `The Wildcard Club` has been `status: ok`
   since 11-22 with zero tracks. Needs a short-form path.
8. **`playlists.py`** takes the first `Ep N` match in a 40-item scan instead of
   the highest, and can return duplicate thumbnails.
9. **No `prune.py`.** Removal of non-roster tracks is still done by hand on
   `tracks.csv`.
10. **Stale copy in `app.py`** — the About tab claims a 500-view floor (`MIN_GAIN`
    is 1) and the Artist Top 10 caption still says "highest-gaining video shown".
    The collab-division line has landed. `pages/2_Artist_Top_100.py` was
    corrected; `app.py` was not.
11. **`docs/` and the tree disagree** in a few places by design — see the retired
    block. Delete retired files when nothing needs them.
12. **`pages/3_Past_Weeks.py` has no entry point.** It is sidebar-only and
    unlinked from `app.py`.
13. **Season bounds are provisional.** `season.json` reads 2027-01-04 →
    2027-12-31. Confirm the year before award work starts.
14. **`subs.csv` growth.** ~500 rows four times daily, roughly 730k rows a year.
    Second-largest file in `data/` within weeks. Watch the commit size. With the
    age-out in place the snapshot set shrinks, which partly offsets it.
15. **Cosmetic list** — empty. Add to it as it comes up.

## Gotchas

- CSV booleans never equal `True` as strings. `normalize_row()` re-derives flags
  on every load for this reason.
- `st.page_link` throws `StreamlitPageNotFoundError` after a page is added
  because the running app's page registry is stale. Manage app → Reboot.
- A run that prints `0 new candidate(s)` usually means nothing was queued, not
  that nothing matched.
- The 21-day recency filter is gone. The 52-week age-out is a different rule —
  do not re-add the 21-day one.
- YouTube `- Topic` channels classify as `original`. Topic channels are
  acceptable avatars but lose to main channels on subscriber count.
- `chart.py` logs `merged N name-only duplicate(s) · M collab(s) split`. If
  `merged` climbs, resolution is regressing. If `M` is 0 on a week with collabs,
  the split is not firing.
- `reset.yml` is destructive and does not re-ingest. After a reset, run Add
  Roster Batch, then Snapshot Views, then Build Weekly Chart — in that order.
  Charting first ranks on flat deltas.
- A reset also drops `archive/`, so every entry comes back `NEW` with no
  movement. It self-corrects once one archive exists.
- `channels.csv` is rewritten from scratch every `sync.py` run. Anything that
  depends on it — `created_at`, `subs.csv`, `artist_channels.csv` — needs `sync`
  to have run first.
- A hidden view count omits `viewCount` from the API response. `snapshot.py`
  skips the row rather than writing 0, because a 0 becomes a phantom spike on
  the next delta.
- `ingest.py` stopping early prints `stopped early: True`. On a `recent` run that
  means the deadline is too tight; raise it and lower `PROBE`.
- The first run after the age-out landed retires most of the catalog. Take a copy
  of `tracks.csv` first and dry-run the count.
