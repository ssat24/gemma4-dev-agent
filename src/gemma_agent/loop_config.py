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
URL = os.environ.get("LLM_URL") or "https://ollama.com/v1"
API_KEY = "EMPTY" if ON_KAGGLE else os.environ["OLLAMA_API_KEY"]
MODEL = os.environ.get("LLM_MODEL") or (None if ON_KAGGLE else "gemma4:31b")  # None = first model listed
EXTRA = {} if ON_KAGGLE else {"reasoning_effort": "high"}  # Ollama: thinking on (vLLM: chat template does it)

# --- Generation (harness GenerationConstraints)
MAX_TOKENS = 16384          # max_output_tokens. min 1, max 32768, harness default 16384
CONTEXT_LIMIT = 32768       # vLLM max_model_len = prompt + thinking + output. Fixed; warn at 90%
RETRIES = 5                 # transient 429/5xx retries. Harness ModelRetryPlugin = 5

# --- Task budget (eval_config.yaml `evaluation:`; we use the harness inference.py defaults)
MAX_TOOL_CALLS = 100        # max_tool_calls. min 1, no max; inference.py default 100 (sample 10: never use)
MAX_TURNS = 500             # max_turns (LLM calls). min 1, max 500 (LoopAgent cap); default 500
MAX_TIME_MIN = 60           # max_time_minutes, agent loop only (setup excluded). min >0; default 60 (sample 1)
MAX_NUDGES = 3              # turns in a row without a tool call; stop after the 3rd. Fixed in harness

# --- Tool limits (HarnessLimits; the task prompt tells the model these exact numbers)
CMD_TIMEOUT = 300           # seconds per run_command (timeout_seconds). min 1; default 300. Timeout ≠ session end
MAX_OUT = 5000              # chars of command stdout/stderr and diff output. Fixed
MAX_FILE_LINES = 150        # lines per read_file call. Fixed
MAX_FILE_CHARS = 10000      # chars per read_file call. Fixed

# --- Cost (Ollama Cloud = flat plan, Kaggle = free → 0 = no cost sent to Langfuse)
PRICE_PER_M = {"input": float(os.environ.get("PRICE_IN_PER_M", 0)),     # USD per 1M input tokens
               "output": float(os.environ.get("PRICE_OUT_PER_M", 0))}  # USD per 1M output tokens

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
