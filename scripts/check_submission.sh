#!/usr/bin/env bash
# Enforce harness submission rules. Fails (exit 1) on any violation.
# Kaggle rules page "Model Selection, Budget, and Harness Rules" (fetched 2026-10-30): 31B, 12B, E4B, E2B (all -qat-w4a16-ct); one model per submission.
# TRACK=main (default): 31B. TRACK=mid: 12B. TRACK=small: E4B/E2B (Small Model Prize). SUB=<dir> checks another bundle.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SUB="${SUB:-$ROOT/submission}"
case "${TRACK:-main}" in
  main)  ALLOWED="gemma-4-31b-it-qat-w4a16-ct" ;;
  mid)   ALLOWED="gemma-4-12b-it-qat-w4a16-ct" ;;
  small) ALLOWED="gemma-4-e4b-it-qat-w4a16-ct gemma-4-e2b-it-qat-w4a16-ct" ;;
  *) echo "FAIL: TRACK must be main, mid or small"; exit 1 ;;
esac
fail=0
err() { echo "FAIL: $*"; fail=1; }

# 1. exactly one root config
roots=$(ls "$SUB" 2>/dev/null | grep -E '^(root_)?agent\.ya?ml$' | wc -l | tr -d ' ')
[ "$roots" = "1" ] || err "need exactly 1 root config (agent.yaml), found $roots"

# 2. no symlinks
[ -z "$(find "$SUB" -type l)" ] || err "symlinks not allowed: $(find "$SUB" -type l)"

# 3. allowed extensions only
bad=$(find "$SUB" -type f ! -name '.gitkeep' ! -name '.DS_Store' \
  ! -name '*.yaml' ! -name '*.yml' ! -name '*.md' ! -name '*.txt' \
  ! -name '*.py' ! -name '*.json' ! -name '*.safetensors')
[ -z "$bad" ] || err "bad file types: $bad"

# 3b. .py only as ADK skill scripts (skills/<name>/scripts/*.py)
badpy=$(find "$SUB" -name '*.py' | grep -vE "^$SUB/skills/[^/]+/scripts/[^/]+\.py$")
[ -z "$badpy" ] || err ".py allowed only in skills/<name>/scripts/: $badpy"

# 4. size < 3 GiB
size=$(du -sk "$SUB" | cut -f1)
[ "$size" -lt 3145728 ] || err "submission is ${size} KiB, must be < 3 GiB"

# 5. single model, one of the track's allowed ones
models=$(grep -rhE '^\s*model:' "$SUB" --include='*.yaml' --include='*.yml' \
  | sed -E 's/.*model:[[:space:]]*//; s/[[:space:]]*$//; s/["'\'']//g; s#^(openai|google|hosted_vllm|custom)/##' | sort -u)
[ "$(echo "$models" | grep -c .)" -le 1 ] || err "one base model only, found: $models"
if [ -n "$models" ] && [[ " $ALLOWED " != *" $models "* ]]; then
  err "track ${TRACK:-main} allows only: $ALLOWED, found: $models"
fi

# 6. token limits <= 32768
for key in max_output_tokens thinking_budget; do
  grep -rhE "^\s*$key:" "$SUB" --include='*.yaml' --include='*.yml' | grep -oE '[0-9]+' | while read -r n; do
    [ "$n" -le 32768 ] || { echo "FAIL: $key=$n > 32768"; exit 1; }
  done || fail=1
done

# 7. forbidden generate_content_config fields
grep -rnE '^\s*(system_instruction|http_options|safety_settings|response_schema):' "$SUB" \
  --include='*.yaml' --include='*.yml' && err "forbidden generate_content_config field"

# 8. harness rules prompt must be wired in
grep -rq 'harness_rules.md' "$SUB" --include='*.yaml' --include='*.yml' \
  || err "prompts/harness_rules.md is not !include-d in any agent yaml"
"$ROOT/scripts/sync_prompt.sh" --check || fail=1

# 9. no thinking_level (breaks vLLM /v1 + LoRA)
grep -rnE '^\s*thinking_level:' "$SUB" --include='*.yaml' --include='*.yml' \
  && err "use include_thoughts + thinking_budget, not thinking_level"

[ "$fail" = 0 ] && echo "OK: submission passes harness rules" || exit 1
