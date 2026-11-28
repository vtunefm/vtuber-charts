# Worklog

Newest first. One entry per session: what changed, why, what broke, what is next.
Settled entries get folded into `STATE.md` and deleted from here.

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
