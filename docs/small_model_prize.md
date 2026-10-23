# Small Model Prize (E2B / E4B track)

## Prize (from the competition announcement)
- **Award**: $10,000 to the highest-ranking submission using **Gemma E2B or Gemma E4B**.
- **Score**: private test set performance. Same submission rules and tie-breaking as the main track.
- **Eligibility**: the submission must explicitly use E2B or E4B as the base model, AND be one of the
  team's **two selected final submissions**. LoRA fine-tuning allowed, same as the main track.
- **Leaderboard**: a separate Kaggle notebook shows daily public standings for small-model entries.
- **Cross-track**: a small-model entry still counts for the general leaderboard and the Paper Track.
- **Deadline**: same as the main track.

## Model options
| Use | Alias (harness registry, HARNESS_README §3.3) | Local (ollama) |
| --- | --- | --- |
| Main track | `gemma-4-31b-it-qat-w4a16-ct` | cloud `gemma4:31b` |
| Small track | `gemma-4-e4b-it` | `gemma4-e4b-32k` (`BACKEND=local`) |
| Small track | `gemma-4-e2b-it` | `gemma4-e2b-32k` (`BACKEND=local-e2b`) |

## Conflict to resolve before building
- Our `data/HARNESS_README.md` §3.2 says Kaggle scoring only allows `gemma-4-31b-it-qat-w4a16-ct`
  (`ALLOWED_MODEL_NAMES`). `scripts/check_submission.sh` enforces that.
- The prize says E2B/E4B are allowed. So the harness copy may be old, or the small-model alias differs
  (maybe a quantized name like the 31B one). **Confirm the exact allowed alias on Kaggle** (new harness
  wheel / discussion / starter notebook) before changing `check_submission.sh`.

## Plan
- Only 2 final submissions: one 31B (main), one E4B (small prize). E4B > E2B unless E2B scores higher.
- Small model = weaker tool use, shorter reasoning. Likely needs: shorter prompt, simpler steps,
  stricter tool-call format rules, maybe a LoRA trained on good 31B trajectories.

## Task checklist
- [ ] Confirm the allowed E2B/E4B alias + any new harness rules on Kaggle.
- [ ] Add a `TRACK=small` option to `scripts/check_submission.sh` (allow only the confirmed alias).
- [ ] Separate small-track bundle (own `agent.yaml` model line) without breaking the 31B bundle.
- [ ] Baseline: `BACKENDS="local local-e2b" scripts/bench_fast.sh <tasks>` with the current prompt.
- [ ] Tune the prompt for the small model; compare E2B vs E4B, pick one.
- [ ] Run on Kaggle vLLM with the real small model (fast loop `LLM_MODEL=...`).
- [ ] Optional: LoRA (rank ≤ 128) from 31B trajectories.
- [ ] Pick final 2 submissions: best 31B + best small.
