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
| Use | Alias (Kaggle rules page, 2026-10-30) | Local (ollama) |
| --- | --- | --- |
| Main track | `gemma-4-31b-it-qat-w4a16-ct` | cloud `gemma4:31b` |
| Small track | `gemma-4-e4b-it-qat-w4a16-ct` | `gemma4-e4b-mlx-32k` (`BACKEND=local-mlx`, default for AutoML; MLX, runs cooler) or `gemma4-e4b-32k` (`BACKEND=local`, GGUF) |
| Small track | `gemma-4-e2b-it-qat-w4a16-ct` | `gemma4-e2b-32k` (`BACKEND=local-e2b`) |

## Resolved: allowed aliases
- Kaggle rules page "Model Selection, Budget, and Harness Rules" lists 31B, 12B, E4B, E2B (all `-qat-w4a16-ct`).
  `scripts/check_submission.sh` `TRACK=small` allows E4B and E2B. The old `data/HARNESS_README.md` §3.2 is stale.
- Build the small bundle with `TRACK=small scripts/build_submission.sh` (default E4B; `SMALL_MODEL=` to change).
  It writes `build/submission_small.zip` and swaps the prompt to `prompts/system_small.md`.

## Plan
- Only 2 final submissions: one 31B (main), one E4B (small prize). E4B > E2B unless E2B scores higher.
- Small model = weaker tool use, shorter reasoning. Likely needs: shorter prompt, simpler steps,
  stricter tool-call format rules, maybe a LoRA trained on good 31B trajectories.

## Task checklist
- [x] Confirm the allowed E2B/E4B alias + any new harness rules on Kaggle (rules page, 2026-10-30).
- [x] Add a `TRACK=small` option to `scripts/check_submission.sh` (allow only the confirmed alias).
- [x] Separate small-track bundle (`build/submission_small/`, E4B model lines) without touching the 31B `submission/`.
- [ ] Baseline: `BACKENDS="local local-e2b" scripts/bench_fast.sh <tasks>` with the current prompt.
- [ ] Tune the prompt for the small model; compare E2B vs E4B, pick one.
- [ ] Run on Kaggle vLLM with the real small model (fast loop `LLM_MODEL=...`).
- [ ] Optional: LoRA (rank ≤ 128) from 31B trajectories.
- [ ] Pick final 2 submissions: best 31B + best small.
