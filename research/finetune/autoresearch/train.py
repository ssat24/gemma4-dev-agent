"""AGENT-EDITED file. One MLX LoRA run with a fixed budget. Prints `val_loss: X` at the end."""
import subprocess, sys, os
CFG = dict(
    model="lmstudio-community/gemma-4-E4B-it-MLX-4bit",  # MLX E4B weights (HF id)
    iters=100, batch_size=1, num_layers=8, learning_rate=1e-5,
    max_seq_length=4096, mask_prompt=True, grad_checkpoint=True, val_batches=-1,
)
D = os.path.dirname(os.path.abspath(__file__))
data = os.environ.get("FT_DATA", os.path.join(D, "..", "data"))
cmd = [sys.executable, "-m", "mlx_lm", "lora", "--train", "--model", CFG["model"], "--data", data,
       "--iters", str(CFG["iters"]), "--batch-size", str(CFG["batch_size"]), "--num-layers", str(CFG["num_layers"]),
       "--learning-rate", str(CFG["learning_rate"]), "--max-seq-length", str(CFG["max_seq_length"]),
       "--val-batches", str(CFG["val_batches"]), "--steps-per-eval", str(CFG["iters"]),
       "--adapter-path", os.path.join(D, "adapter")]
if CFG["mask_prompt"]: cmd.append("--mask-prompt")
if CFG["grad_checkpoint"]: cmd.append("--grad-checkpoint")
sys.exit(subprocess.call(cmd))
