"""Config for notebooks/03-fast-loop.py. Limits mirror the competition harness (data/HARNESS_README.md §2.4, §5, §7)."""

import hashlib
import json
import os
from pathlib import Path


def load_dotenv(path):
    """Repo .env (gitignored) → os.environ, without overriding what is already set (Jupyter has no shell env)."""
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                os.environ.setdefault(*(x.strip().strip('"') for x in line.split("=", 1)))


def short_hash(*parts):
    """8-char content hash: same content → same version, any edit → new version."""
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:8]


# Kaggle runs this module exec'd from the kernel script (no __file__); paths then come from env vars
ROOT = Path(__file__).resolve().parents[2] if "__file__" in globals() else Path.cwd()
load_dotenv(ROOT / ".env")

WORKFLOW_VERSION = "fast-loop-3.0"  # bump by hand when loop, grading or tracing logic changes

# --- Model / backend
TASK = os.environ.get("TASK", "fastapi_14786")
ON_KAGGLE = bool(os.environ.get("LLM_URL"))  # set by scripts/kaggle_fast_loop_header.py (vLLM, competition model)
# BACKEND=cloud: big model on Ollama Cloud (default). BACKEND=local: small model on local ollama (fast, free, weaker)
BACKENDS = {"cloud": ("https://ollama.com/v1", "gemma4:31b"),
            "local": ("http://localhost:11434/v1", "gemma4-e4b-32k"),       # scripts/setup_local_ollama.sh: e4b + 32k ctx
            "local-e2b": ("http://localhost:11434/v1", "gemma4-e2b-32k"),   # setup_local_ollama.sh gemma4:e2b gemma4-e2b-32k
            "local-mlx": ("http://localhost:11434/v1", "gemma4-e4b-mlx-32k")}  # setup_local_ollama.sh gemma4:e4b-mlx gemma4-e4b-mlx-32k (Apple MLX weights, cooler)
# Small Model Prize (docs/small_model_prize.md): local/local-e2b = the E4B/E2B small track, cloud = the 31B main track
BACKEND = "kaggle" if ON_KAGGLE else os.environ.get("BACKEND", "cloud")
URL = os.environ.get("LLM_URL") or BACKENDS[BACKEND][0]
API_KEY = ("EMPTY" if ON_KAGGLE else "ollama" if BACKEND.startswith("local") else os.environ["OLLAMA_API_KEY"])
MODEL = os.environ.get("LLM_MODEL") or (None if ON_KAGGLE else BACKENDS[BACKEND][1])  # None = first model listed
EXTRA = {} if ON_KAGGLE else {"reasoning_effort": "high"}  # Ollama: thinking on (vLLM: chat template does it)

def env_num(name, default):
    """Env override for a budget/sampling knob (kaggle_eval.sh sets them from a bundle). Unset = default."""
    v = os.environ.get(name)
    return default if v in (None, "") else type(default)(v)


# --- Generation (harness GenerationConstraints)
MAX_TOKENS = env_num("MAX_TOKENS", 16384)          # max_output_tokens. min 1, max 32768, harness default 16384
SAMPLING = {k.lower(): float(os.environ[k]) for k in ("TEMPERATURE", "TOP_P") if os.environ.get(k)}  # unset = server default
CONTEXT_LIMIT = 32768       # vLLM max_model_len = prompt + thinking + output. Fixed; warn at 90%
RETRIES = 5                 # transient 429/5xx retries. Harness ModelRetryPlugin = 5

# --- Task budget (eval_config.yaml `evaluation:`; we use the harness inference.py defaults)
MAX_TOOL_CALLS = env_num("MAX_TOOL_CALLS", 100)        # max_tool_calls. min 1, no max; inference.py default 100 (sample 10: never use)
MAX_TURNS = env_num("MAX_TURNS", 500)             # max_turns (LLM calls). min 1, max 500 (LoopAgent cap); default 500
MAX_TIME_MIN = env_num("MAX_TIME_MIN", 60)           # max_time_minutes, agent loop only (setup excluded). min >0; default 60 (sample 1)
MAX_NUDGES = 3              # turns in a row without a tool call; stop after the 3rd. Fixed in harness

# --- Tool limits (HarnessLimits; the task prompt tells the model these exact numbers)
CMD_TIMEOUT = env_num("CMD_TIMEOUT", 300)           # seconds per run_command (timeout_seconds). min 1; default 300. Timeout ≠ session end
MAX_OUT = 5000              # chars of command stdout/stderr and diff output. Fixed
MAX_FILE_LINES = 150        # lines per read_file call. Fixed
MAX_FILE_CHARS = 10000      # chars per read_file call. Fixed

# --- Cost (Ollama Cloud = flat plan, Kaggle = free → 0 = no cost sent to Langfuse)
PRICE_PER_M = {"input": float(os.environ.get("PRICE_IN_PER_M", 0)),     # USD per 1M input tokens
               "output": float(os.environ.get("PRICE_OUT_PER_M", 0))}  # USD per 1M output tokens

# Task difficulty easy|medium|hard (research/tasks/difficulty.csv, analysis only: never shown to the model)
DIFFICULTY_FILE = ROOT / "research" / "tasks" / "difficulty.csv"
DIFFICULTY = next((ln.split(",")[2] for ln in (DIFFICULTY_FILE.read_text().splitlines() if DIFFICULTY_FILE.exists() else [])
                   if ln.startswith(TASK + ",")), "unknown")

GRADE_WITH_GOLD = os.environ.get("GOLD") == "1"  # True = grade the gold patch instead (sanity check, model not used)

# --- Paths
DATA_DIR = Path(os.environ.get("TASK_DATA_DIR", ROOT / "data"))
WORK = Path(os.environ.get("FAST_WORK", ROOT / "build" / "fast" / TASK))
REPO = WORK / "repo"
VENV = WORK / ".venv"
WHEELS = os.environ.get("FAST_WHEELS")       # offline wheel dir for the test env (None = use uv + PyPI)
PROMPT_FILE = Path(os.environ.get("AGENT_PROMPT", ROOT / "submission" / "prompts" / "harness_rules.md"))  # = agent.yaml instruction
SECRET_PREFIXES = ("LANGFUSE_", "OLLAMA_", "KAGGLE_")   # model's shell must not see keys (`env` → trace)

# Harness continuation messages (§5.3), picked by how the turn ended
NUDGE_LENGTH = ("Your previous response reached the token limit while thinking before a tool call was completed. "
                "Do NOT repeat your analysis in thought—keep reasoning under a few sentences and emit your next "
                "tool call immediately, or call submit_patch when you have completed and verified your changes.")
NUDGE_STOP = ("Please continue your work using the available tools, or call submit_patch when you have completed "
              "and verified your changes.")
