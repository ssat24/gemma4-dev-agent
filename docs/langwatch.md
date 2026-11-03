# LangWatch guide (this repo)

Scope: (a) agent tracing, (b) evaluation, (c) dev workflow. Sources cited inline. Items marked **unverified** were not confirmed in docs or installed SDK.

Repo state today:
- `src/gemma_agent/monitor.py` wraps `langwatch.setup()`, `langwatch.trace()`, `add_evaluation()`. No-op without `LANGWATCH_API_KEY`.
- `research/automl_small/run_local.py` calls `monitor.init()` once and `monitor.record_task()` per eval task.
- `.env.example` lists `LANGWATCH_API_KEY` and `LANGWATCH_ENDPOINT` (commented-out example for self-host URL).
- Installed SDK: `langwatch` 1.4.0 in `.venv` (verified from package source).

## Setup

- Cloud endpoint: `https://app.langwatch.ai`. OTLP traces: `https://app.langwatch.ai/api/otel/v1/traces`, HTTP/protobuf or JSON only, no gRPC. Source: https://langwatch.ai/docs/integration/opentelemetry/guide.md
- Get a key: Settings > API Keys, format `sk-lw-<id>_<secret>`. Key is shown once. Personal and service keys exist. Source: https://langwatch.ai/docs/platform/api-keys.md
- Legacy "Project API Key" (project setup page) still works and carries its project, so it needs no project id. Same source.
- Env vars the SDK reads (verified in installed SDK source and docs):
  - `LANGWATCH_API_KEY`: required.
  - `LANGWATCH_PROJECT_ID`: required for keys made under Settings > API Keys (docs). Not required for legacy project key. Source: https://langwatch.ai/docs/integration/python/guide.md
  - `LANGWATCH_ENDPOINT`: optional, defaults to cloud. Source: same guide. (One reference snippet uses `LANGWATCH_ENDPOINT_URL`; SDK source greps `LANGWATCH_ENDPOINT`. Use `LANGWATCH_ENDPOINT`.)
  - `LANGWATCH_DEBUG=true`: debug logs. Same guide.
  - `LANGWATCH_SKIP_OTEL_SETUP`: skip global OTel setup. Installed SDK only.
- Self-host, two paths:
  - Docker Compose: `docker compose -f infra/compose.yml --project-directory . up`, UI on port 5560, needs 4 CPU / 8 GB / 20 GB. Docs call it "the quickest way to try LangWatch locally". Source: https://langwatch.ai/docs/self-hosting/deployment/docker-compose.md
  - Helm (Kubernetes): production path. Source: https://langwatch.ai/docs/self-hosting/overview.md
  - Needs Postgres, ClickHouse (`CLICKHOUSE_URL`, app refuses to start without it), Redis. Source: https://langwatch.ai/docs/self-hosting/configuration/environment-variables.md
  - Unlicensed self-host: no volume cap. Source: https://langwatch.ai/docs/self-hosting/licensing.md
  - Docker Compose suitability for production: **unverified**.

## What we send

Cloud (default):
- Span input/output are captured by default (`capture_input`, `capture_output` = True). Source: https://langwatch.ai/docs/integration/python/reference.md
- Platform default privacy: content Captured, PII redaction Essential, secrets redaction On. Source: https://langwatch.ai/docs/platform/data-privacy.md
- Data privacy can set Input, Output, System, Tool calls to Captured / Restricted / Dropped. Dropped removes content at ingestion and cannot be recovered. Applies to new traces only. Source: same page.
- Policy does not cover content copied into dataset rows or exported files. Source: same page. Relevant because task text in datasets is not protected by the policy.

What `monitor.py` sends today, per task:
- Trace name `"<bundle>/<task>"` (task id = private-repo task name, e.g. `fastapi_14616`).
- Metadata: bundle, task, backend, stop reason, step count.
- Output string: `passed=... patch_chars=... tests=...`. Patch text itself is not sent (only length).
- Evaluation `hidden_tests`: pass/fail, score, details `tests=... patch_chars=... stop=...`.
- Open: what exactly `tests` contains (test names? failure text?). **Unverified**. Check `r["tests"]` in `run_local.py` before using cloud.

Self-hosted:
- Only a daily usage report (counts, no traces, prompts, dataset rows, or evals). Source: https://langwatch.ai/docs/self-hosting/data-and-telemetry.md
- Turn off with `DISABLE_USAGE_STATS=true` (same page).

Decision for our private repo: either self-host, or on cloud set Input/Output/Tool calls to Dropped (or Restricted) and keep metadata-only traces. User decides.

## Monitoring (agent traces)

Integration path for our agents (Google ADK style, Ollama / vLLM via OpenAI-compatible endpoint, no OpenAI/LangChain):

- Google ADK instrumentor exists: `GoogleADKInstrumentor` from `openinference-instrumentation-google-adk>=0.1.11`, passed as `langwatch.setup(instrumentors=[...])`. Docs example uses the Gemini API (`GOOGLE_API_KEY`). Source: https://langwatch.ai/docs/integration/python/integrations/google-ai.md
  - Works with our Ollama/vLLM routing: **unverified**.
- OpenAI client autotrack: `langwatch.get_current_trace().autotrack_openai_calls(client)`. Should apply to an `OpenAI(base_url=...)` client pointing at our endpoint. Source: https://langwatch.ai/docs/integration/python/guide.md. Ollama/vLLM specifics: **unverified**.
- LiteLLM instrumentation exists if we route through LiteLLM: https://langwatch.ai/docs/integration/python/integrations/lite-llm.md (not needed unless we add LiteLLM).
- Tool calls: `@langwatch.span(type="tool")` for custom tools. Source: https://langwatch.ai/docs/integration/python/tutorials/tracking-tool-calls.md
- Conversations/runs grouping: `thread_id`. Source: https://langwatch.ai/docs/integration/python/tutorials/tracking-conversations.md (fit for one eval run: **unverified**).
- Token/cost tracking from usage fields: https://langwatch.ai/docs/integration/python/tutorials/tracking-llm-costs.md (works for our endpoints: **unverified**).

What must be written by hand:
- One trace per agent run (`langwatch.trace(...)`) with metadata.
- One span per model call (set input/output, tokens) and per tool call.
- Trace-level output and a `add_evaluation(...)` for pass/fail.
- Flush: SDK flushes on process exit. A killed process can lose traces. Source: https://langwatch.ai/docs/integration/python/guide.md

Installed SDK signatures (verified, `.venv/.../langwatch`):
- `setup(api_key, endpoint_url, instrumentors, debug, skip_open_telemetry_setup, ...)`
- `trace(name, metadata, input, output, capture_input, capture_output, ...)` as decorator or context manager.
- `add_evaluation(*, name, passed, score, label, details, status, ...)`.
- `monitor.py` calls match these.

## Evaluation

- Experiments (run a dataset, score rows, compare runs): https://langwatch.ai/docs/evaluations/experiments/sdk.md
  - Python: `exp = langwatch.experiment.init("name")`, `for idx, row in exp.loop(df.iterrows()):`, `exp.log("metric", index=idx, passed=..., score=...)`.
  - Installed SDK has `Experiment.run(...)` and `Experiment.evaluate(...)` (`experiment/experiment.py`). Python docs show `loop`/`log`; `run` in Python: **unverified** in docs.
  - Built-in evaluators via `evaluation.evaluate("ragas/faithfulness", ...)`. Not needed: our pass/fail comes from hidden tests, not a judge.
- Datasets: create / get / list via `langwatch.dataset.*`, `get_dataset(slug).to_pandas()`. Source: https://langwatch.ai/docs/datasets/programmatic-access.md
  - Our 40-task set: one row per task id plus task description/inputs. Expected output = "tests pass" (no LLM judge needed).
- Fit for our loop:
  - Keep `record_task` traces for debugging single runs.
  - Use experiments to compare bundles (base vs flow variants) on the same 40-task dataset.
  - Whether experiment UI fits our 40 tasks cleanly: **unverified**.
- Online monitors / guardrails exist but are for production traffic. Not relevant now. Source: https://langwatch.ai/docs/evaluations/online-evaluation/overview.md

## Dev loop

- Default is off. Set `LANGWATCH_API_KEY` (and `LANGWATCH_PROJECT_ID` if key from Settings) in `.env` only. Never commit it.
- Verify: `LANGWATCH_DEBUG=true`, run one task via `research/automl_small/run_local.py`. Trace should appear within seconds. Source: integration guide above.
- Keep monitoring off in CI and in `submission/` builds. Submission must stay declarative (CLAUDE.md section 1); no LangWatch code goes there.
- Coding-assistant access to traces: `npx langwatch` CLI and MCP server. Source: https://langwatch.ai/docs/integration/cli.md and https://langwatch.ai/docs/integration/mcp.md (not set up; optional).
- `monitor.py` loads only `LANGWATCH_*` lines from `.env`. It does not read other keys.

## Open questions

- Is our current `LANGWATCH_API_KEY` a legacy project key or a Settings key? If Settings key, `LANGWATCH_PROJECT_ID` is missing from `.env.example` and `monitor.py`. Unknown without reading `.env` (not read, by design).
- Exact content of `tests` in trace output: **unverified**.
- Cloud region / data residency for `app.langwatch.ai`: **unverified**.
- Cloud data retention period: **unverified** (page exists: https://langwatch.ai/docs/platform/data-retention.md, not read).
- Ollama/vLLM through OpenAI-compatible client with autotrack or ADK instrumentor: **unverified**.
- Python experiment `run` vs `loop`/`log`: **unverified**.
- Self-host Compose for real use vs Helm only: **unverified**.
- Privacy call (self-host vs cloud + Dropped): user decision.
