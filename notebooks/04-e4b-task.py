# %% E4B single-task loop: run one task with the small model (Small Model Prize track, docs/small_model_prize.md)
# Each cell below runs the same-named cell of notebooks/03-fast-loop.py (same tools, grading, Langfuse trace).
# Only the defaults differ. Run cell by cell in an editor, or whole:
#   .venv/bin/python -u notebooks/04-e4b-task.py
#   TASK=rich_3535 AGENT_PROMPT=prompts/e4b.md .venv/bin/python -u notebooks/04-e4b-task.py
# Prereq: `ollama serve` + scripts/setup_local_ollama.sh (creates gemma4-e4b-32k)
import importlib
import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] if "__file__" in globals() else Path.cwd()

# %% Knobs (env wins, so the same file works from the shell and from an editor; re-run the Setup cell after a change)
os.environ.setdefault("TASK", "fastapi_14372")    # medium: make Depends()/Security() hashable
os.environ.setdefault("BACKEND", "local")         # local = gemma4-e4b-32k (GGUF), local-mlx = gemma4-e4b-mlx-32k (MLX, cooler), local-e2b = E2B, cloud = 31B
# os.environ["AGENT_PROMPT"] = str(ROOT / "prompts" / "e4b.md")   # try a small-model prompt (default: submission/prompts/harness_rules.md)

# %% Pre-flight: local ollama up and the model pulled
if os.environ["BACKEND"].startswith("local"):
    want = {"local": "gemma4-e4b-32k", "local-e2b": "gemma4-e2b-32k", "local-mlx": "gemma4-e4b-mlx-32k"}[os.environ["BACKEND"]]
    try:
        with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=5) as r:
            have = [m["name"].split(":")[0] for m in json.load(r)["models"]]
    except OSError:
        sys.exit("ollama not running: start `ollama serve` in another terminal")
    if want not in have:
        sys.exit(f"model {want} missing: run scripts/setup_local_ollama.sh (have: {have})")
    print("ollama ok:", want)


# %% Setup: load 03-fast-loop.py definitions (tools, Agent, grade); reload config so changed env vars apply
FAST_LOOP = ROOT / "notebooks" / "03-fast-loop.py"
CELLS = {c.split("\n", 1)[0].strip(): c for c in FAST_LOOP.read_text().split("# %%")[1:]}


def cell(title):
    """Run the 03-fast-loop.py cell whose title starts with `title`, in this file's globals."""
    code = "# %%" + next(c for t, c in CELLS.items() if t.startswith(title))
    exec(compile(code, str(FAST_LOOP), "exec"), globals())


for mod in ("gemma_agent.loop_config", "gemma_agent.loop_tracing"):
    if mod in sys.modules:
        importlib.reload(sys.modules[mod])
for title in ("Setup", "System prompt", "Tools", "Task + workspace", "Agent"):   # definitions only, no run
    cell(title)
print("task:", cfg.TASK, "| backend:", cfg.BACKEND, "| model:", cfg.MODEL, "| prompt:", cfg.PROMPT_FILE.name)

# %% Load task + fresh workspace (re-run before a new agent run)
cell("Load task")

# %% Agent: new conversation + trace (re-run to restart the agent)
cell("Agent:")

# %% Agent loop (re-run to continue after a stop)
cell("Agent loop")

# %% Patch
cell("Patch")

# %% Grade, close the trace, cost
cell("Grade")

# %% Run log: one row per event
cell("Run log")

# %% Last messages (what the model said and saw at the end)
for m in (agent.messages[-4:] if agent else []):
    print(f"--- {m['role']}\n{str(m.get('content'))[:800]}")

# %% Code-graph tools: how they work (copy of harness swegemma/tools/graph.py + swegemma/graph/*, no networkx)
# The harness ships 2 precomputed files per task, keyed by <repo short name>_<base_commit>:
#   data/graphs/<key>.json      nodes = every function/class/method {id, text = its source}, edges = {source, target, type}
#   data/embeddings/<key>.npz   node id -> 256-float vector (one per node, same ids as the graph)
# fastapi_14372: 3689 nodes, 2444 edges, ALL edges have type "calls" (lowercase).
# Node ids are dotted module paths: "fastapi.params.Depends", "fastapi.dependencies.utils.analyze_param".
#
# Name lookup (resolve), used by all 3 tools. First hit wins:
#   1. exact id  2. id ends with ".<name>"  3. same, case-insensitive  4. substring
#   On ties: fewest dots, then shortest id. So "Depends" -> "fastapi.params.Depends", not a method.
#
# get_code_neighbors(node, edge_type=None, max_neighbors=50)
#   resolve(node), then every node on an edge out of it (what it calls) or into it (who calls it), sorted A-Z, cut to 50.
#   No direction in the output. edge_type is an exact match: "CALLS" (README example) finds NOTHING here, use "calls".
# search_similar_code(query, k=10)
#   NOT text search. There is no embedding model in the sandbox, so `query` must be a symbol name:
#   resolve(query) -> its stored vector -> cosine vs all nodes -> top k {node_name, code, similarity}.
#   A sentence like "hash of dependency" resolves to nothing -> 0 results.
# get_code_subgraph(nodes)
#   resolve each name, keep only the found ones, return them + the edges BETWEEN them (induced subgraph).
#   Good for "does A call B?" across 3-5 symbols you already know.
# All 3 count toward the 100 tool-call budget. Graph = whole repo incl. docs_src/tests: filter by the "fastapi." prefix yourself.
import numpy as np

GRAPH_KEY = f"{row.repo.split('/')[-1]}_{row.base_commit}"
G = json.loads((cfg.DATA_DIR / "graphs" / f"{GRAPH_KEY}.json").read_text())
EMB = dict(np.load(cfg.DATA_DIR / "embeddings" / f"{GRAPH_KEY}.npz"))
CODE = {n["id"]: n.get("text", "") for n in G["nodes"]}
EDGES = [(e["source"], e["target"], e.get("type")) for e in G["edges"]]
print(GRAPH_KEY, "| nodes", len(CODE), "| edges", len(EDGES), "| types", sorted({t for *_, t in EDGES}), "| vectors", len(EMB))


def resolve(name):
    low = name.lower()
    for test in (lambda n: n == name, lambda n: n.endswith(f".{name}") or n.endswith(f";{name}"),
                 lambda n: n.lower() == low or n.lower().endswith(f".{low}") or n.lower().endswith(f";{low}"),
                 lambda n: name in n or low in n.lower()):
        hits = [n for n in CODE if test(n)]
        if hits:
            return min(hits, key=lambda n: (n.count(".") + 1, len(n)))
    return None


def get_code_neighbors(node, edge_type=None, max_neighbors=50):
    r = resolve(node)
    found = {t if s == r else s for s, t, ty in EDGES if r in (s, t) and edge_type in (None, ty)} if r else set()
    found = sorted(found)[:max_neighbors]
    return ok(node=node, neighbors=found, count=len(found))


def search_similar_code(query, k=10):
    r = resolve(query)
    q = EMB.get(r) if r else None
    if q is None:
        return ok(query=query, results=[], count=0)
    names = list(EMB)
    m = np.stack([EMB[n] for n in names])
    sims = m @ q / (np.linalg.norm(m, axis=1).clip(1e-10) * max(np.linalg.norm(q), 1e-10))
    res = [dict(node_name=names[i], code=CODE.get(names[i], ""), similarity=round(float(sims[i]), 4))
           for i in np.argsort(-sims) if names[i] != r][:k]
    return ok(query=query, results=res, count=len(res))


def get_code_subgraph(nodes):
    keep = {r for r in map(resolve, nodes) if r}
    edges = [{"from": s, "to": t, "type": ty} for s, t, ty in EDGES if s in keep and t in keep]
    return ok(nodes=sorted(keep), edges=edges, node_count=len(keep), edge_count=len(edges))


# %% Try them on this task (fastapi_14372: Depends/Security unhashable)
print("resolve('Depends') ->", resolve("Depends"))
print(cut(get_code_neighbors("Depends"), 1500))                       # who calls / is called by Depends
print(json.loads(get_code_neighbors("Depends", edge_type="CALLS"))["count"], "<- 'CALLS' upper case: 0 hits")
hits = json.loads(search_similar_code("Depends", k=5))["results"]   # nearest vectors to Depends' vector
for h in hits:
    print(f"{h['similarity']:.3f}  {h['node_name']}")
print(json.loads(search_similar_code("make dependencies hashable"))["count"], "<- free text: 0 hits")
print(get_code_subgraph(["Depends", "Security", "analyze_param", "get_param_sub_dependant"]))   # edges between them

# %%
