# Local shim: OpenAI /v1 -> Ollama native /api/chat (LOCAL ONLY, never in a bundle)
Why: LiteLLM 1.83 `ollama_chat/` drops assistant `tool_calls` + tool_call_id/name from history, so gemma4:31b
sees empty assistant turns and writes tool calls as text (`call:...<tool_call|>`). The shim keeps them.
- Start: `.venv/bin/python -I automl/shim/shim.py [--port 11500] [--recover-leaks]` (key from env OLLAMA_API_KEY,
  never logged; log: build/shim/shim.log; `--default-think` = think:true without reasoning_effort).
- Stop: Ctrl-C (or `pkill -f automl/shim/shim.py`). Health: `curl 127.0.0.1:11500/health`.
- Run a tier (starts and stops its own shim, results in results/automl/<v>/<tier>_shim_*, shim.log inside):
  `automl/shim/run_shim_tier.sh v000 smoke`   (env: RECOVER_LEAKS=1, SHIM_PORT, CONCURRENCY, ONLY_IDS)
- By hand: start shim, then same `swegemma eval ... --models-yaml automl/models_shim.yaml` as run_tier.sh.
- Minimal human change to run_tier.sh instead: add `elif [ "${DEV_BACKEND:-}" = shim ]; then MODELS_YAML=automl/models_shim.yaml; BACKEND_KEY=dummy`
  plus a shim start; `run_shim_tier.sh` is a standalone copy of its logic (keep in sync by hand).
- `--recover-leaks` (default OFF, experiment only): parse text-form calls into tool_calls; count on stderr.
- Thinking in history: kept only on assistant turns that carry tool_calls, dropped elsewhere.
- Tests: `.venv/bin/python -I automl/shim/test_shim.py` (fake upstream); `zsh -ic '.venv/bin/python -I automl/shim/test_real.py'` (real call).
- Leak rate from a results dir: `.venv/bin/python -I automl/shim/leakcount.py <results_dir>`.
