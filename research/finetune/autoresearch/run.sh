#!/usr/bin/env bash
# Usage: run.sh "<idea>"  -> trains (train.py), parses last Val loss, appends a row to results.tsv
set -uo pipefail
cd "$(dirname "$0")"
IDEA="${1:-unnamed}"
[ -f results.tsv ] || printf 'commit\tval_loss\tstatus\tidea\n' > results.tsv
uv run --with "mlx-lm[train]" python train.py > run.log 2>&1
VAL=$(grep -oE "Val loss [0-9.]+" run.log | tail -1 | awk '{print $3}')
if [ -z "$VAL" ]; then S=crash; VAL=-; else S=ok; fi
printf '%s\t%s\t%s\t%s\n' "$(git rev-parse --short HEAD)" "$VAL" "$S" "$IDEA" | tee -a results.tsv
