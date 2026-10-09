# %% Load data
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1] if "__file__" in globals() else Path.cwd().resolve().parent
DATA_DIR = ROOT / "data"

tasks = pd.read_json(DATA_DIR / "tasks.jsonl", lines=True)
print(tasks.shape)
print(tasks.dtypes)
tasks.head()

# %% One easy task to learn from
row = tasks.set_index("instance_id").loc["fastapi_14786"]

print("REPO:   ", row.repo)
print("COMMIT: ", row.base_commit)
print("\n--- ISSUE (what the agent reads) ---\n")
print(row.problem_statement)
print("\n--- FIX (gold patch, never shown to the agent) ---\n")
print(row.patch)
print("\n--- TESTS (hidden, used for grading) ---\n")
print(row.test_patch)

# %%
