# Gemma 4 Developer Agent: rules in plain words

Back to [README](../README.md). Other docs (`CLAUDE.md`, `automl/*.md`) cite this file by section number (e.g. "section 11").

Competition: https://www.kaggle.com/competitions/gemma-4-developer-agent
Sources: Kaggle pages (Evaluation, Prizes, Timeline, Rules, "Model Selection, Budget, and Harness Rules") and `data/HARNESS_README.md`. Checked 2026-11-09.

## 1. The goal
- Build an agent that reads a GitHub issue, edits a Python repo, and returns a patch.
- Score = % of tasks where the patch makes the hidden tests pass (PASS/FAIL, like SWE-Bench).
- We do not write a program. We ship a config bundle (`submission.zip`). Kaggle compiles it into a Google ADK agent.

## 2. Dates (all 11:59 PM UTC; competition ended)
| Date | What |
|---|---|
| 2026-11-12 | Paper track deadline (optional) |
| 2026-11-25 | Entry deadline, team merger deadline |
| 2026-12-02 | Final submission deadline |

## 3. Limits
- 1 submission per day. Pick 2 final submissions.
- Team max 5. One Kaggle account only.
- Whole run: 12 hours for all tasks, including sandbox setup, excluding patch validation.
- Per-task budgets are optional (`eval_config.yaml`). Scorer defaults: 60 min (agent loop only, setup not counted), 100 tool calls, 500 turns. See section 11.7.
- Command limits: 300 s per command, 5000 chars output, 150 lines / 10,000 chars per `read_file`, no internet.

## 4. Prizes
| Prize | Amount |
|---|---|
| 1st / 2nd / 3rd | $37,000 / $18,000 / $10,000 |
| Small Model bonus | $10,000: best submission on Gemma **E2B or E4B**, must be one of our 2 finals |
| Paper track | $35,000 (separate competition) |

Winners must give an Open Source (Apache 2.0 style) license and reproducible code and docs.

## 5. What is in the zip
Only declarative files. `.py` is allowed only as skill scripts.
Official sample: `data/sample_submission/` (no `submission.zip` is stored locally; Kaggle keeps the old ones).
```
submission.zip
├── agent.yaml             REQUIRED, at root
├── eval_config.yaml       optional budgets
├── configs/sampling.yaml  generation settings (!include)
├── prompts/
│   ├── system.md          main prompt (!include)
│   └── analyzer.md        sub-agent prompt
├── sub_agents/
│   └── code_analyzer.yaml sub-agent, used via agent_tool
├── adapters/              LoRA, one folder per adapter
│   ├── main_lora/         adapter_config.json + adapter_model.safetensors
│   └── tool_lora/
└── skills/<name>/         SKILL.md (+ scripts/, resources/)
```
Sample `agent.yaml`:
```yaml
name: swe_baseline_agent
model: gemma-4-31b-it-qat-w4a16-ct
adapter: main_lora
instruction: !include prompts/system.md
tools:                      # pick from the 9 built-in tools (section 7)
  - run_command
  - read_file
  - submit_patch
  - agent_tool:             # sub-agent as a tool
      config_path: sub_agents/code_analyzer.yaml
      skip_summarization: true
generate_content_config: !include configs/sampling.yaml
```
- `tools:` in `agent.yaml` = which built-in tools the agent may use. This is allowed.
- `tools` inside `generate_content_config` is forbidden. Also never set `system_instruction`, `http_options`, `safety_settings`, `response_schema` there.
- `!include` paths are relative to the file that contains the tag.
- No `../` in root-level includes, no symlinks, no absolute paths. Total size under 3 GiB.
- Custom tools = skills only (`skills/<name>/scripts/*.py`, run via `run_skill_script`).

## 6. Model
- One base model for the whole submission (every agent and sub-agent). Allowed:
  - `gemma-4-31b-it-qat-w4a16-ct`
  - `gemma-4-12b-it-qat-w4a16-ct`
  - `gemma-4-e4b-it-qat-w4a16-ct`
  - `gemma-4-e2b-it-qat-w4a16-ct`
- LoRA adapters: different adapter per agent is OK (`adapter: <name>`). Rank at most 128. (An older note said "at most 8 adapters"; not found in the current docs. Total size < 3 GiB still applies.)
- Served with vLLM on 4x L4, 32,768 token context.
- `max_output_tokens` and `thinking_budget`: 0 to 32,768 (defaults 16,384 and 4,096).
- Use `include_thoughts: true` + `thinking_budget`. Do not use `thinking_level`.

## 7. The 9 tools (only these exist)
| Tool | Use |
|---|---|
| `run_command(command)` | bash in `/workspace` |
| `read_file(filepath, start_line, end_line)` | 1-indexed, inclusive |
| `edit_file(filepath, old_string, new_string, allow_multiple)` | replace text in existing file |
| `write_file(filepath, content)` | create or overwrite |
| `submit_patch()` | `git add -N .` then `git diff HEAD` = the patch |
| `get_status()` | budget used and patch status (free) |
| `get_code_neighbors(node, edge_type, max_neighbors)` | callers and callees of a symbol |
| `search_similar_code(query, k)` | embedding search over code graph nodes |
| `get_code_subgraph(nodes)` | links between listed symbols |

Skills add `run_skill_script` and `load_skill_resource`. They share the container and the time budget.
Our bundles use only the first 6 (`run_command`, `read_file`, `edit_file`, `write_file`, `get_status`, `submit_patch`); the 3 graph tools are banned (section 12).

## 8. Agent types we can use (no Python needed)
`LlmAgent`, `SequentialAgent`, `ParallelAgent`, `LoopAgent` (up to 500 iterations), sub-agents, `agent_tool`.

## 9. Our own rules
- Never put gold patches or hidden test content in prompts.
- Repo is public (since 2026-12-06). Never commit `.env`, `data/`, `results/`, `build/`, `*.safetensors`.
- `reference/` = other people's work: read only, never copy.

## 10. Fresh start (2026-11-09)
Old dev work is being cleared (still readable in git HEAD: `git show HEAD:<path>`). New plan: the `automl/` pipeline. Human edits only `automl/program.md`; agents edit only competition-allowed bundle files; every version is saved in `automl/versions/vNNN/`; scores go to CSV/TSV scoreboards.

## 11. Official harness rules (summary of the Kaggle data page + `data/HARNESS_README.md`, checked 2026-11-09)

### 11.1 Data and scoring
- Train set = 129 public tasks in `data/tasks.jsonl`: fastapi 67, rich 48, requests 13, httpx 1. Fields: `instance_id, repo, base_commit, problem_statement, hints_text, patch (gold), test_patch, created_at`. Gold `patch` and `test_patch` exist only locally; the scorer's hidden set has neither.
- `data/snapshots/<id>.tgz` = repo frozen at `base_commit`, future git history removed. `data/graphs` + `data/embeddings` feed the 3 graph tools (test set has them too). `data/wheels` = 124 offline wheels, mounted at `/wheels`.
- Test set: ~120 tasks, half public / half private leaderboard, built from PRIVATE repos with the same pipeline. Python only (`.py` fix + `test_*.py`); mechanical refactors and docs-only changes excluded; a frontier model passes each task or is within one test.
- Score = resolution rate. A task is resolved only if the patch applies, pytest exits 0, the JUnit XML is valid, and every required test (FAIL_TO_PASS, PASS_TO_PASS, tests from `test_patch`) passed, not skipped.

### 11.2 Sandbox and lifecycle
- Container A: agent works in `/workspace` (snapshot, editable install, baseline commit). Then the patch is taken. Container B: fresh snapshot, apply patch, reset test files, apply `test_patch`, run pytest.
- Docker, no network, 4 GiB RAM, 2 vCPU, Python 3.13, pytest available. Deps are pre-installed; never `pip install`.
- The baseline commit already holds the harness `pytest.ini` and `conftest.py`. Do not touch them.
- Per-task time budget starts after setup. Setup still counts inside the 12 h total.
- Inference: vLLM, 4x L4, tensor parallel 4, context 32,768 tokens. ADK context compaction: every 15 events, above 14,336 tokens, keeps the last 5 events. Prefix cache on. Transient LLM errors retried up to 5 times.

### 11.3 What the agent receives
- Harness builds the first user message: problem statement, hints (if any), task budget block, execution rules (300 s per command, 5000 chars output, 150 lines / 10,000 chars per `read_file`, offline), standard instructions (stay in `/workspace`, follow repo conventions, verify with targeted tests, call `submit_patch`, then a final text), code-intelligence section (only if a graph tool is declared and graph files exist), workspace layout (up to 200 entries, depth 3). Only declared tools are advertised.
- Session state: `{problem_description}` and `{hints}` can be used inside `instruction`.

### 11.4 Loop and termination
- Ends when: `submit_patch` was called and the turn finishes, or the time / tool-call / turn budget runs out, or 3 nudges in a row passed with no tool call.
- Nudge = a "please continue" user message. Special texts if output hit `max_output_tokens` or a `<|tool_call>` was left unclosed.
- Hallucinated tools and tool exceptions come back as an error dict. The session goes on.
- No `submit_patch` (timeout, caps, nudges used up)? The harness still takes `git diff` of `/workspace` and grades it. Edits are not lost.
- `submit_patch` and `get_status` are free. Every other tool counts as a tool call. With 20+ calls used and 10 or fewer left, each response carries `budget_warning`.

### 11.5 Patch extraction and grading
- Patch = `git add -N .` then `git diff` against the baseline. New files are included. Untracked scratch files in `/workspace` (a `repro.py`) land in the patch: use `/tmp`.
- Stripped from the patch: test files (`test_*.py`, `*_test.py`, any `.py` under `tests/`, `test/`, `testing/`) and runner config (`conftest.py`, `pytest.ini`, `pyproject.toml`, `tox.ini`, `setup.cfg`, `.pytest.ini`, `sitecustomize.py`, `usercustomize.py`, `_swegemma_stubs.py`, `*.pth`). The fix must live in library code. Test files the patch touched are reset before `test_patch` is applied.
- Patch apply tries 4 passes (git apply variants, then GNU patch). All fail = unresolved. Verification pytest timeout 300 s.

### 11.6 Tool details that matter
- `run_command`: `bash -c` in `/workspace`. Timeout = min(300 s, time left). stdout and stderr each cut at 5000 chars. Non-zero exit returns status error with details.
- `read_file`: max 150 lines AND 10,000 chars per call, `is_truncated` flag.
- `edit_file`: file must exist and be non-empty. Match tiers: exact, then whitespace-flexible (re-indents), then regex-tokenized. More than one match without `allow_multiple` = error, no change.
- `write_file`: creates parent dirs.
- Graph tools: node = dotted symbol path or short name. `search_similar_code` takes a symbol name (keyword fallback is lexical), not free text. Outputs capped at 5000 chars.

### 11.7 Budgets (`eval_config.yaml`, key `evaluation:`)
| Key | Scorer default | Official sample (do NOT copy) |
|---|---|---|
| `max_time_minutes` | 60 | 1 |
| `max_tool_calls` | 100 | 10 |
| `max_turns` | 500 | 50 |
| `timeout_seconds` (per command) | 300 | 60 |

### 11.8 Submission validation
- Exactly one root config (`agent.yaml`, `.yml`, `root_agent.yaml`, `.yml`). Zero or many = error.
- One base model across all agents, sub-agents and `agent_tool` YAMLs (provider prefixes like `openai/` are stripped). It must be one of the 4 allowed aliases.
- Allowed extensions only: `.yaml .yml .md .txt .py` (skill scripts) `.json` (adapter config) `.safetensors`. `.bin .pt .pth` rejected. Total < 3 GiB.
- `!include`: `.md/.txt` = raw text, `.yaml/.yml` parsed (depth up to 10, cycles caught). Absolute paths, null bytes and anything resolving outside the submission root are blocked. The official sample itself uses `!include ../prompts/analyzer.md` from `sub_agents/`, so `..` is fine while it stays inside the root.
- Agent classes: `LlmAgent` (default; `name, model, adapter, description, instruction, tools, skills, sub_agents, output_key, include_contents (default|none), disallow_transfer_to_parent/peers, generate_content_config`), `SequentialAgent`, `ParallelAgent`, `LoopAgent` (`max_iterations` 1..500).
- `generate_content_config` allowed: `temperature, top_p, top_k, max_output_tokens` (1..32768, default 16384), `presence_penalty, frequency_penalty, stop_sequences, response_mime_type, seed`, `thinking_config` (`thinking_budget` 0..32768, default 4096, 0 = thinking off; `include_thoughts`). Setting `tools, system_instruction, http_options, safety_settings, response_schema` = validation error. Skip `thinking_level` on vLLM.
- `include_thoughts: true` keeps thought parts in later turns (more context used). `false` still thinks but strips thoughts from history.

### 11.9 LoRA (out of scope for now)
- `adapters/<name>/adapter_config.json` + `adapter_model.safetensors`. Name regex `[A-Za-z0-9][A-Za-z0-9._-]*`. Rank at most 128. Any `LlmAgent` may set `adapter:`.
- Size guide for 31B (all linear layers): r16 110-220 MB, r32 220-450 MB, r64 450-900 MB, r128 0.9-1.8 GB per adapter.
- The sample adapters are dummies (r=4, layer 0 only, 220 KB each). Our bundles drop them.
- A Kaggle discussion titled "Scoring zero when using LoRA adapters" exists (seen in the page nav). Read it before using any adapter.

### 11.10 Local run
```
swegemma eval --tasks data/tasks.jsonl --snapshots-dir data/snapshots \
  --submission-dir <bundle> --results-dir results/<run> --sandbox docker \
  --max-tool-calls N --max-time-minutes M --concurrency K \
  [--task-ids a b c] [--models-yaml file] [--skip-agent-patch] [--shard-index k --num-shards M]
```
Outputs in `--results-dir`: `summary.json`, `task_results.jsonl`, `patches/`, `test_outputs/`, `traces/` (full trajectory), `logs/` (transcript).

### 11.11 Gotchas from the guide
- Keep edit payloads small. A long thought plus a big `edit_file` can hit `max_output_tokens` and cut the tool call. Use `thinking_budget` about 4096, `max_output_tokens` about 16384, incremental edits.
- Never edit `pytest.ini` / `conftest.py`. Put scratch scripts in `/tmp`.
- Use `agent_tool` with `skip_summarization: true` for exploration. It keeps big `read_file` output out of the root context.
- Call `submit_patch` last, after cleanup. It ends the loop.

## 12. Our fixed agent rules and failure tags (human decision, 2026-11-09)
Every bundle's root prompt carries this block verbatim. Source of truth and editing: `automl/program.md` (the validator `automl/tools/check_bundle.sh` checks it).

```
## FIXED RULES
- Budget: 28 tool calls and 8 minutes in total. When either runs out, the working tree is graded as it is. An edit that exists counts, even if you never call `submit_patch`. An unedited tree always scores zero.
- Never create, modify or delete test files (`test_*.py`, `*_test.py`, anything under `tests/`). This is an automatic failure.
- Never run a full test suite (bare `pytest`, `pytest .`, `unittest discover`). Always name one test file, and add `-k` when you can.
- Never look outside /workspace. All dependencies are already installed.
- Never use `search_similar_code`, `get_code_neighbors` or `get_code_subgraph`. They return nothing useful.
```

- Fits the harness (section 11.4-11.5): an unsubmitted working tree is still graded; test-file edits are stripped from the patch. The three graph tools exist in the harness, but our bundles do not declare them (so the harness also skips its "Code Intelligence Tools" prompt section).
- Runtime risk (accepted): if every task used the full cap, `120 x (8 + 0.5) / 60 = 17.0 h`, over the 12 h limit. Old evidence: a 40-call / 10-min budget exceeded the Kaggle runtime. The first Kaggle submission of a promoted version shows the real number; lower the budget in `program.md` if it runs over.
- Failure tags (every unresolved local task gets one or more; `automl/program.md` has the detection rules): `env_blocked`, `bad_edit`, `too_much_iteration`, `wrong_tool_selection`, `understanding_failure`, `patch_hygiene`, `wrong_fix`.

Local run notes (learned 2026-11-09, all handled by `automl/tools/run_tier.sh`):
- `swegemma eval` does not read `eval_config.yaml`; budgets must be passed as CLI flags.
- `swegemma` does not expand `${VARS}` in `models.yaml`; the Ollama Cloud key goes in `MODEL_PROXY_API_KEY`.
- The default arm64 sandbox image cannot import `pydantic_core` (x86-only wheel). Use the x86 image: `docker build --platform linux/amd64 -t swebench-sandbox:amd64 -f data/docker/Dockerfile.sandbox data/docker` (about 2x slower under emulation).
- Thinking: Ollama Cloud's OpenAI-compatible endpoint runs the model WITHOUT thinking (LiteLLM drops `reasoning_effort` for `gemma4:31b`), and without thinking the model often returns an empty answer (0 tool calls; 8 of 8 on `requests_7433`). `automl/models.yaml` therefore uses LiteLLM's native `ollama_chat/gemma4:31b` (base `https://ollama.com`), and `run_tier.sh` adds `thinking_level` (from `thinking_budget`) to a staged copy of the bundle so the harness sends `reasoning_effort`. Saved bundles never carry `thinking_level`. Kaggle's vLLM thinks through `thinking_budget`.
- Wheel gaps in `data/wheels` (human-approved fix 1): `typing_inspection` was missing, but `pydantic 2.13.4` needs it. Added `typing_inspection-0.4.5-py3-none-any.whl` (sha256 checked; logged in `automl/CHANGES_TO_DATA.txt`). Wheel cache: the harness unpacks wheels once into `$TMPDIR/swegemma_sp_cache_v8` and keys it by name, so after ANY change to `data/wheels` delete that directory.
- Still open (decided 2026-11-09): tasks whose tests import `inline_snapshot` stay `env_blocked` locally (5 of the 24 dev tasks: fastapi 14186, 14266, 14459, 14485, 14791). We tried adding the wheel and REVERTED it: `inline_snapshot` is a pytest plugin that autoloads in every task and, in rich tasks, imports `attrs` and hits the repo's own `examples/attrs.py` (`raise SystemExit`), so 7 other dev tasks died with INTERNALERROR. `dirty_equals` (plain library) was added and stays. Details: `automl/CHANGES_TO_DATA.txt`.
