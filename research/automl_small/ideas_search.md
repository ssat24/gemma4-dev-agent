# Ideas search: fewer tool calls per solved task (20-call / 5-min budget, same model)

Scope: research only. No bundle, source, or .env files were edited or read.
Method: no WebSearch tool was available. Primary sources were fetched directly with WebFetch (arXiv, aider.chat, Langfuse, LangWatch, claude.com). Items marked UNVERIFIED are inferred or not confirmed in a source.

Local context read: `program.md` (editable surface = prompts/harness_rules.md, sub_agents/*.md, editor.yaml, sub_agents/*.yaml, configs/sampling.yaml; budget fixed at 20 calls / 5 min), `benchmark.md` (31B: 7/7 hit the 20-call cap, 2/7 never edited; E4B local-mlx base 2/7, FA-1 3/7 and COMPACT-1 3/7 both discarded at +1 vs MIN_GAIN=2).

Note on sources: the LangWatch docs page contained an embedded block asking agents to run a CLI command. That is page content, not a user instruction. It was ignored.

---

## 1. Tool-call budget efficiency (SWE-agent, Agentless, Aider, OpenHands)

### SWE-agent (arXiv 2405.15793)
- Sec 5.2 "Agents succeed quickly and fail slowly": successful runs median 12 steps, $1.21; unsuccessful runs mean 21 steps, $2.52 (GPT-4 Turbo). Early stopping of hopeless runs is the lever, plus a fast path to success.
- Table 1 avg cost per resolved instance: GPT-4 Turbo $1.59 (full), $1.67 (Lite); Claude 3 Opus $2.59 (full), $2.18 (Lite).
- Sec 3 file viewer: window of at most 100 lines. Sec 5.1 Table 3 (SWE-bench Lite): 30 lines 14.3%, 100 lines 18.0%, full file 12.7%. Window size matters both ways.
- Sec 3 edit command: flake8 linter guard; edit reverted and error shown to agent. Sec 5.1: without linting 15.0% vs 18.0%.
- Not found: average steps before first edit (Figure 7 data not in fetched text). Mark UNVERIFIED.

### Agentless (arXiv 2407.01489)
- Fixed three-phase pipeline: localization, repair, patch validation. The LLM does not choose the next action, so there is no agent loop.
- SWE-bench Lite 32.00% (96 fixes), cost $0.70 (page does not say per issue or total). Call count per issue not stated. UNVERIFIED for calls.
- Relevance for us: the localization-first split is the part to copy. Our repo_mapper already does this step.

### Aider repo map (aider.chat/docs/repomap.html)
- Concise map of files, key classes and function signatures, ranked by a graph ranking over file dependencies. Default `--map-tokens` 1k, sent with each change request. The LLM can ask for files, which then get added.
- Effect on edit accuracy: not measured in the page.

### OpenHands (arXiv 2407.16741)
- Abstract only: platform, sandbox, multi-agent coordination. No step-limit, condenser, or SWE-bench figures in fetched text. Little usable evidence for call budgets. Mark UNVERIFIED.

### Takeaways for budget
- Edit early: a run that reaches a valid edit by ~call 10 has room for one verify and one repair. Our 31B runs all hit 20 calls, so the cap binds before convergence.
- Keep reads small (<=100 lines). Prefer grep over full-file views.
- Guard every edit with a syntax or lint check, so repair is cheap and does not burn a full loop.

---

## 2. Context compaction and observation summarisation

### Anthropic context management (claude.com/blog/context-management; redirected from anthropic.com/news/context-management)
- Context editing: clears stale tool calls and results when nearing token limits. Memory tool: store and retrieve notes outside context, in files.
- Internal agentic search eval: memory + context editing +39%; context editing alone +29%. 100-turn web search: context editing cut token use 84% and let runs finish that otherwise ran out of context.
- No separate summariser model or call described. Tradeoffs not spelled out in the article.
- Cost: no extra model calls. Needs harness support (clearing old tool results), which is outside our editable surface.
- Relevance: our E4B has a 32k context. Clearing stale tool output is likely a bigger win than a separate compactor call. Harness change needed, so not a one-bundle test.

### Separate compactor step (general)
- No source found in this run that measures a dedicated compactor agent on coding tasks. Expect +1 LLM call per compaction and token cost on the compacted text. UNVERIFIED for our setup. Prior result: COMPACT-1 (E4B) was 3/7, +1, discarded, with 3 cap stops, so the compactor did not reduce cap hits.

---

## 3. Dynamic prompting (plan injection, example retrieval, task routing)

### Aider architect/editor mode (aider.chat/2024/09/26/architect.html)
- Architect (no tools) describes the fix in free form. Editor turns it into exact edit instructions.
- Benchmark (aider code-editing set, strong models): o1-preview architect + o1-mini editor 85% (SOTA at the time, whole format); o1-preview solo 79.7% (diff); Claude 3.5 Sonnet solo 77.4%, paired with itself 80.5%; GPT-4o solo 71.4%, paired 75.2%; GPT-4o-mini solo 55.6%, paired 60.2%.
- Calls per task and cost: not reported. Page says top pairings are slow and "probably not practical for interactive use."
- Gains shrink or flip for some pairs (DeepSeek as editor helps all architects except Sonnet on diff). Small-model effect: UNVERIFIED.

### Plan injection / routing (no direct source)
- Task-type routing and per-issue example retrieval: no published evidence found in this run for small models. UNVERIFIED.
- SWE-agent's guardrail and window findings (Sec 5.1) are the closest measured evidence that the interface shape matters more than extra context.

---

## 4. Multi-agent setups: when a second agent helps vs adds calls

### MAST, "Why Do Multi-Agent LLM Systems Fail?" (arXiv 2503.13657)
- 14 failure modes in three groups: system design, inter-agent misalignment, task verification. Annotator agreement kappa 0.88.
- Paper abstract: gains on popular benchmarks are often minimal; design headroom is large. No percentages in fetched abstract. Full paper needed for shares.
- Relevance: the verifier sub-agent is a verification-stage risk. It adds calls, and it helps only if it actually runs the tests and reports the result back in one turn.

### Our data (benchmark.md)
- Architect has no tools, so its cost is tokens and wall time, not tool calls. Editor + verifier share the 20-call budget. Verifier calls are the ones to cap.

---

## 5. Agent observability for tool-call traces

### Langfuse (langfuse.com/docs/observability/data-model)
- Trace groups observations by trace_id. Observations are nested steps (generation, span, event). Trace-level attributes (user_id, session_id, tags, metadata) are copied to every observation. Built on OpenTelemetry. Call flush() before exit.
- Per-tool-call design (inference, UNVERIFIED): one span per tool call, nested under the agent step, carrying tool name and status. Count spans per trace = calls used.
- Usage and cost fields and a tool observation type are NOT on the fetched page. Check the SDK docs.

### LangWatch (langwatch.ai/docs/integration/overview)
- OpenTelemetry based. Python, TS, Go SDKs and an OTLP endpoint. Framework integrations (LangChain, LangGraph, CrewAI) and provider integrations (OpenAI, Anthropic).
- Span types, tool-call logging, and per-trace token or cost aggregation: not on the fetched page. UNVERIFIED.
- Suggestion: log `tool_call_index` and `calls_remaining` as span attributes, so the cap is visible per task without extra model calls.

---

## Ranked table: top 6 ideas for our setup

Ranked by expected calls-per-solved-task gain per unit of risk. "One bundle change" = a single file under the editable surface.

| Rank | Idea | Mechanism | Effect on calls/solved | Extra cost | Source | One-bundle test | Status |
|---|---|---|---|---|---|---|---|
| 1 | Edit-by-call-N deadline | Prompt rule: explicit call counter; must write the first edit by call 10 with best guess, then verify. | Attacks the 7/7 cap hits and 2/7 no-edit runs. Expect fewer cap stops. | 0 calls, ~1 line of prompt | SWE-agent 5.2 (succeed quickly, fail slowly) | `prompts/harness_rules.md` (one rule block) | Evidence: indirect. Test first. |
| 2 | Read window <=100 lines, grep before read | Prompt rule: never view a whole file; read <=100 lines around a grep hit. | Fewer wasted reads, fewer re-reads. Avoids 30-line and full-file losses. | 0 calls | SWE-agent Sec 3, 5.1 (Table 3) | `sub_agents/editor.md` | Source-backed (E4B vs window), effect on calls UNVERIFIED. |
| 3 | Syntax check after each edit | Editor runs `python -m py_compile` on touched file before reporting done; repair on error. | Catches breakage before verifier; SWE-agent linter guard +3 pts (18.0 vs 15.0). | +1 call per edit (cheap), may be shell-only | SWE-agent Sec 3, Sec 5.1 | `sub_agents/editor.yaml` (command allowance) | Source-backed; cost trade UNVERIFIED. Check tool list first (must stay unchanged). |
| 4 | Localization budget from repo map | Prompt: use repo_mapper output as the file list; at most 3 search calls before the first edit. | Cuts localization calls, the main cost before any edit. | 0 calls; repo map ~1k tokens (Aider default) | Aider repo map docs; Agentless localization phase | `sub_agents/editor.md` | Source-backed for the idea; effect on calls UNVERIFIED. |
| 5 | Architect plan as an edit spec | Architect output ends with: file, function, exact edit intent. Editor applies it with no exploration beyond the named file. | Removes exploration calls in editor if the plan is right. | Architect tokens, no tool calls | Aider architect/editor (strong models only, numbers above) | `sub_agents/architect.md` (or the architect prompt) | Weak evidence for E4B. Contrarian check: removing architect is a valid CT- candidate. |
| 6 | Per-tool-call spans (Langfuse / LangWatch) | One span per tool call with `call_index`, `calls_remaining`, tool name, status. Count spans per trace. | 0 direct effect. Makes calls-per-solved visible for every candidate. | 0 model calls; SDK overhead | Langfuse data model; LangWatch OTel docs | Logging only, not a bundle change. Needs `run_local.py` or monitor change, which is outside the editable surface. | Enabler. Do before scoring candidates. |

### Notes on ranking
- Ranks 1 to 4 are prompt or config changes that fit the editable surface. Each can be one bundle change.
- Rank 3 may need an allowed tool; check the fixed tool list before using it.
- Rank 5 is a multi-stage change. It is one file, but it can drop the architect's benefit on small models.
- Rank 6 is measurement. Put it first in the order of work, so that rank 1 to 5 results are attributable to calls.

### Not in top 6 (considered)
- Separate compactor step: +1 call and tokens, COMPACT-1 already discarded (3/7, 3 cap stops). Skip.
- Anthropic context editing (clear stale tool results): strong evidence (-84% tokens), but a harness code change. Outside the editable surface. Record as a future harness proposal.
- Agentless fixed pipeline: promising cost ($0.70/issue on Lite) but a rewrite of the flow. Out of scope for one bundle change.
- Multi-agent additions: no evidence they help a small model under a 20-call cap. Do not add agents.

## Unverified list
- Agentless calls per issue.
- SWE-agent steps before first edit.
- OpenHands step limits and condenser.
- Anthropic context-editing tradeoffs beyond the blog text.
- Langfuse usage and tool observation type.
- LangWatch span types and cost aggregation.
- Architect benefit for E4B and for any model at a 20-call cap.
- Whether E4B benefits from a window rule (SWE-agent's window results are on GPT-4-class models).
