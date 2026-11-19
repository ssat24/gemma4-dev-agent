"""Kaggle GPU kernel: LoRA SFT of Gemma 4 E4B on build/finetune/sft_smith.jsonl (segments format).

Kaggle: GPU T4 x2 or P100, Internet ON. Dataset attached: shashisatyam/gemma4-sft-smith-v1.
Env knobs: MAX_STEPS (smoke: 5), MAX_PER_REPO (25), EPOCHS (1), LR (1e-4), RANK (16), MAX_LEN (8192).
Output: /kaggle/working/adapter/{adapter_config.json,adapter_model.safetensors}
Masking: only segments with train=true (assistant thought + tool calls) get labels.
Adapter is trained on bf16/4bit unsloth/gemma-4-E4B-it. MUST be re-tested on the served
gemma-4-e4b-it-qat-w4a16-ct in vLLM before it goes in a bundle (thinking channel non-empty, tool calls parse).
"""
import collections, glob, json, os, random, subprocess, sys

subprocess.run([sys.executable, "-m", "pip", "install", "-q", "unsloth", "unsloth_zoo"], check=False)

import torch
from unsloth import FastModel

MAX_LEN = int(os.environ.get("MAX_LEN", 8192))
MAX_STEPS = int(os.environ.get("MAX_STEPS", -1))
MAX_PER_REPO = int(os.environ.get("MAX_PER_REPO", 5))
EPOCHS = float(os.environ.get("EPOCHS", 1))
LR = float(os.environ.get("LR", 2e-4))
RANK = int(os.environ.get("RANK", 16))
BASE_ALIAS = "gemma-4-e4b-it-qat-w4a16-ct"

model, tok = FastModel.from_pretrained(
    "unsloth/gemma-4-E4B-it", max_seq_length=MAX_LEN, load_in_4bit=True, dtype=torch.float16)
model = FastModel.get_peft_model(
    model, finetune_vision_layers=False, finetune_language_layers=True,
    finetune_attention_modules=True, finetune_mlp_modules=True,
    r=RANK, lora_alpha=RANK, lora_dropout=0.0, bias="none", random_state=3407)
tk = getattr(tok, "tokenizer", tok)  # processor -> tokenizer

path = glob.glob("/kaggle/input/**/sft_smith.jsonl", recursive=True)[0]
rows = [json.loads(l) for l in open(path)]
random.Random(1).shuffle(rows)
per = collections.Counter(); keep = []
for r in rows:
    if per[r["repo"]] < MAX_PER_REPO:
        per[r["repo"]] += 1; keep.append(r)
print("rows", len(rows), "kept", len(keep), "repos", len(per))


def encode(r):
    ids, labels = [], []
    for s in r["segments"]:
        t = tk(s["text"], add_special_tokens=False)["input_ids"]
        ids += t; labels += t if s["train"] else [-100] * len(t)
    return ids[:MAX_LEN], labels[:MAX_LEN]

data = [encode(r) for r in keep]
data = [d for d in data if any(l != -100 for l in d[1])]
n_tok = sum(len(i) for i, _ in data); n_tr = sum(sum(l != -100 for l in lab) for _, lab in data)
print(f"examples {len(data)} tokens {n_tok} trained {n_tr} ({100*n_tr/n_tok:.1f}%)")
# sanity: first example text must contain thought channel + tool call tokens
print(tk.decode([i for i, l in zip(*data[0]) if l != -100][:200]))


class DS(torch.utils.data.Dataset):
    def __len__(self): return len(data)
    def __getitem__(self, i): return {"input_ids": data[i][0], "labels": data[i][1]}


def collate(b):
    m = max(len(x["input_ids"]) for x in b); pad = tk.pad_token_id or 0
    ids = torch.tensor([x["input_ids"] + [pad] * (m - len(x["input_ids"])) for x in b])
    lab = torch.tensor([x["labels"] + [-100] * (m - len(x["labels"])) for x in b])
    att = torch.tensor([[1] * len(x["input_ids"]) + [0] * (m - len(x["input_ids"])) for x in b])
    return {"input_ids": ids, "labels": lab, "attention_mask": att}

from transformers import Trainer, TrainingArguments
args = TrainingArguments(
    output_dir="/kaggle/working/out", per_device_train_batch_size=1, gradient_accumulation_steps=8,
    num_train_epochs=EPOCHS, max_steps=MAX_STEPS, learning_rate=LR, lr_scheduler_type="cosine",
    warmup_steps=5, logging_steps=5, save_strategy="steps", save_steps=20, save_total_limit=1, report_to="none",
    fp16=not torch.cuda.is_bf16_supported(), bf16=torch.cuda.is_bf16_supported(),
    optim="adamw_8bit", gradient_checkpointing=True, remove_unused_columns=False, seed=3407)
Trainer(model=model, args=args, train_dataset=DS(), data_collator=collate).train()

out = "/kaggle/working/adapter"
model.save_pretrained(out)
cfg = json.load(open(f"{out}/adapter_config.json")); cfg["base_model_name_or_path"] = BASE_ALIAS
json.dump(cfg, open(f"{out}/adapter_config.json", "w"), indent=2)
for f in os.listdir(out): print(f, os.path.getsize(f"{out}/{f}"))
