"""LangWatch monitoring for the agent runs (traces + evaluations). Optional: no key = no-op.

Setup: put LANGWATCH_API_KEY (and optional LANGWATCH_ENDPOINT) in .env. Never commit the key.
Usage:
    from gemma_agent import monitor
    monitor.init()                                   # once per process
    monitor.record_task(bundle="base", task="fastapi_14616", stop={...}, passed=False, patch_chars=675)
"""
import os

try:
    import langwatch
except ImportError:          # langwatch not installed: monitoring silently off
    langwatch = None

_ON = False
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _load_dotenv_langwatch():
    """Read only LANGWATCH_* lines from .env (no values printed, no other keys touched)."""
    p = os.path.join(_ROOT, ".env")
    if not os.path.exists(p):
        return
    for line in open(p, encoding="utf-8", errors="replace"):
        k, _, v = line.strip().partition("=")
        if k.startswith("LANGWATCH_") and k not in os.environ:
            os.environ[k] = v.strip().strip('"').strip("'")


def init():
    """Connect to LangWatch if a key is set. Returns True when tracing is live."""
    global _ON
    _load_dotenv_langwatch()
    key = os.environ.get("LANGWATCH_API_KEY")
    if not (langwatch and key):
        return False
    langwatch.setup(api_key=key, endpoint_url=os.environ.get("LANGWATCH_ENDPOINT") or None)
    _ON = True
    return True


def record_task(bundle, task, stop=None, passed=None, patch_chars=0, tests=None, backend=None):
    """One trace per eval task: metadata + a pass/fail evaluation. No-op when monitoring is off."""
    if not _ON:
        return
    stop = stop or {}
    with langwatch.trace(name=f"{bundle}/{task}",
                         metadata={"bundle": bundle, "task": task, "backend": backend or "",
                                   "stop": str(stop.get("reason", "")), "steps": stop.get("steps") or 0}) as t:
        t.update(output=f"passed={passed} patch_chars={patch_chars} tests={tests}")
        t.add_evaluation(name="hidden_tests", passed=bool(passed), score=1.0 if passed else 0.0,
                         details=f"tests={tests} patch_chars={patch_chars} stop={stop.get('reason')}")
