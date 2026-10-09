"""Package submission/ into build/submission.zip via scripts/build_submission.sh, then verify the zip."""

import subprocess
import zipfile
from pathlib import Path

import pandas as pd


def build(root):
    """Run scripts/build_submission.sh (runs check_submission.sh first). Returns (ok, log text)."""
    proc = subprocess.run(["bash", str(Path(root) / "scripts" / "build_submission.sh")],
                          cwd=root, capture_output=True, text=True)
    return proc.returncode == 0, (proc.stdout + proc.stderr).strip()


def verify_zip(zip_path):
    """Check the zip against swegemma limits. Returns (contents DataFrame, list of problems)."""
    from swegemma.config import ALLOWED_SUBMISSION_EXTENSIONS, MAX_SUBMISSION_SIZE_BYTES

    with zipfile.ZipFile(zip_path) as zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
    df = pd.DataFrame([{"file": i.filename, "bytes": i.file_size,
                        "ext_ok": Path(i.filename).suffix.lower() in ALLOWED_SUBMISSION_EXTENSIONS}
                       for i in infos])
    problems = []
    if df.empty:
        return df, ["zip is empty"]
    total = int(df["bytes"].sum())
    if total > MAX_SUBMISSION_SIZE_BYTES:
        problems.append(f"too big: {total:,} bytes > {MAX_SUBMISSION_SIZE_BYTES:,}")
    problems += [f"extension not allowed: {f}" for f in df.loc[~df["ext_ok"], "file"]]
    if "agent.yaml" not in set(df["file"]):
        problems.append("agent.yaml missing at zip root")
    return df, problems


def package(root, zip_name="submission.zip"):
    """Build + verify. Returns dict(ok, zip_path, log, contents, problems)."""
    zip_path = Path(root) / "build" / zip_name
    ok, log = build(root)
    if not ok:
        return {"ok": False, "zip_path": zip_path, "log": log, "contents": pd.DataFrame(), "problems": ["build failed"]}
    contents, problems = verify_zip(zip_path)
    return {"ok": not problems, "zip_path": zip_path, "log": log, "contents": contents, "problems": problems}
