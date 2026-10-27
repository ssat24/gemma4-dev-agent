#!/usr/bin/env bash
# Fetch both leaderboards (main = Kaggle public LB, small = Ryan Holbrook's daily E2B/E4B notebook) + our submissions.
# Saves raw CSVs to results/leaderboard/<date>/ (gitignored) and prints top N + our row + day-over-day change.
# Usage: scripts/leaderboard.sh [TOP=10]
set -euo pipefail
cd "$(dirname "$0")/.."
COMP=gemma-4-developer-agent
SMALL_NB=ryanholbrook/gemma-4-developer-agent-small-model-leaderboard
ME="${KAGGLE_TEAM:-Shashi Satyam}"
TOP="${1:-10}"
OUT="results/leaderboard/$(date +%F)"
mkdir -p "$OUT"
k() { kaggle "$@" 2>&1 | { grep -v "outdated .kaggle. version" || true; }; }

k competitions leaderboard "$COMP" -d -p "$OUT" -q >/dev/null
unzip -o -q "$OUT/$COMP.zip" -d "$OUT" && rm "$OUT/$COMP.zip"
mv "$OUT"/*publicleaderboard*.csv "$OUT/main.csv"
k kernels output "$SMALL_NB" -p "$OUT/small_nb" >/dev/null
mv "$OUT/small_nb/leaderboard.csv" "$OUT/small.csv" && rm -rf "$OUT/small_nb"
k competitions submissions "$COMP" > "$OUT/ours.txt"

python3 -I - "$OUT" "$ME" "$TOP" <<'EOF'
import csv, sys
from pathlib import Path
out, me, top = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
prev = sorted(p for p in out.parent.iterdir() if p.is_dir() and p.name < out.name)
def rows(p):
    with open(p, encoding="utf-8-sig") as f:
        return [{"rank": int(r["Rank"]), "team": r["TeamName"], "score": float(r.get("Score") or r["PublicScore"])}
                for r in csv.DictReader(f)]
for board in ("main", "small"):
    cur = rows(out / f"{board}.csv")
    old = {r["team"]: r for r in rows(prev[-1] / f"{board}.csv")} if prev and (prev[-1] / f"{board}.csv").exists() else {}
    print(f"\n== {board.upper()} ({len(cur)} teams)" + (f", vs {prev[-1].name}" if old else ""))
    for r in cur[:top] + [r for r in cur if r["team"] == me]:
        o = old.get(r["team"])
        delta = "" if not o else f"  ({o['rank'] - r['rank']:+d} rank, {r['score'] - o['score']:+.2f})" if (o["rank"], o["score"]) != (r["rank"], r["score"]) else "  (=)"
        print(f"{'>>' if r['team'] == me else '  '} {r['rank']:5}  {r['score']:.2f}  {r['team'][:40]}{delta}" + ("" if old and o else "  NEW" if old else ""))
EOF
echo; echo "== OUR SUBMISSIONS"; head -6 "$OUT/ours.txt"
echo; echo "saved $OUT"
