import argparse
import csv
import os

from ingest import CHANNELS, load_name_index, partners, read_tracks, write_tracks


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
