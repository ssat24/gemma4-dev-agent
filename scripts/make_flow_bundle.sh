#!/usr/bin/env bash
# Convert submission/ (root + editor.yaml + prompts/) into the research bundle layout run_cloud.py / notebooks/03-fast-loop.py expect.
# Usage: scripts/make_flow_bundle.sh <name>   -> research/autoprompt/bundles/<name>  (a COPY: later edits to submission/ do not affect it)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NAME="${1:?bundle name}"
B="$ROOT/research/autoprompt/bundles/$NAME"
rm -rf "$B"; mkdir -p "$B/sub_agents" "$B/configs"
cp "$ROOT"/submission/sub_agents/*.md "$ROOT"/submission/sub_agents/*.yaml "$B/sub_agents/"
cp "$ROOT/submission/configs/sampling.yaml" "$B/configs/"
cp "$ROOT/submission/eval_config.yaml" "$B/"
cp "$ROOT/submission/prompts/harness_rules.md" "$B/sub_agents/harness_rules.md"
sed -e 's#!include prompts/harness_rules.md#!include harness_rules.md#' -e 's#!include configs/sampling.yaml#!include sampling.yaml#' \
    "$ROOT/submission/editor.yaml" | sed -e 's#config_path: sub_agents/verifier.yaml#config_path: verifier.yaml#' > "$B/sub_agents/editor.yaml"
sed -e 's#config_path: editor.yaml#config_path: sub_agents/editor.yaml#' "$ROOT/submission/agent.yaml" > "$B/agent.yaml"
echo "bundle: $B"
