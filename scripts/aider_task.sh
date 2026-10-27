#!/usr/bin/env bash
# Run aider (Gemma 4 31B on Ollama Cloud) interactively on one task snapshot.
# usage: scripts/aider_task.sh <task_id>      e.g. fastapi_13207
# Needs OLLAMA_API_KEY in env. Work copy: /tmp/aider_<task_id> (throwaway).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
T="${1:?task id, e.g. fastapi_13207}"
: "${OLLAMA_API_KEY:?set OLLAMA_API_KEY (see ~/.zshrc)}"
W="/tmp/aider_$T"
if [ ! -d "$W/.git" ]; then
  mkdir -p "$W" && tar xzf "$ROOT/data/snapshots/$T.tgz" -C "$W"
  BASE=$(python3 -c "import json,sys
for l in open('$ROOT/data/tasks.jsonl'):
    d=json.loads(l)
    if d['instance_id']=='$T': print(d['base_commit'])")
  git -C "$W" checkout -q "$BASE" 2>/dev/null || echo "note: base commit not in snapshot, using snapshot HEAD"
  python3 -c "import json
for l in open('$ROOT/data/tasks.jsonl'):
    d=json.loads(l)
    if d['instance_id']=='$T': open('$W/ISSUE.txt','w').write(d['problem_statement'])"
fi
shift; cd "$W"
export OPENAI_API_BASE=https://ollama.com/v1 OPENAI_API_KEY="$OLLAMA_API_KEY"
echo "work dir: $W   (issue text in ISSUE.txt: use '/read-only ISSUE.txt')"
exec aider --llm-history-file "$W/.aider.llm.history" --config "$ROOT/research/aider/aider.conf.yml" --model-settings-file "$ROOT/research/aider/model.settings.yml" "$@"
