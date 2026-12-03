#!/usr/bin/env bash
# Metered GitHub commit search for one year (usage: fetch_commits.sh YEAR OUTDIR), one month at a time, with backoff on rate limits.
set -u


YEAR="${1:?year}"; OUT="${2:?output dir}"; mkdir -p "$OUT"
for m in 01 02 03 04 05 06 07 08 09 10 11 12; do
  start="$YEAR-$m-01"
  end=$(date -d "$start +1 month -1 day" +%F)
  f="$OUT/commits-$YEAR-$m.json"
  [ -s "$f" ] && { echo "skip $m (have it)"; continue; }
  for attempt in 1 2 3 4 5 6 7 8; do
    if gh search commits --author=@me --committer-date="$start..$end" --limit 1000 \
         --json repository,sha,commit > "$f.tmp" 2> "$OUT/err.txt"; then
      mv "$f.tmp" "$f"; echo "month $m: $(python3 -I -c 'import json,sys;print(len(json.load(open(sys.argv[1]))))' "$f") commits"; break
    fi
    wait=$((attempt * 120)); echo "month $m attempt $attempt failed ($(head -c 80 "$OUT/err.txt")); sleeping ${wait}s"
    sleep "$wait"
  done
  sleep 90
done
echo DONE
