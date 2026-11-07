# Benchmark: easy set (7 tasks), all runs

Task set: `research/tasks/small_easy.txt`. Pass = hidden tests pass on the agent's patch.
Mean minutes are NOT comparable across backends (local MLX vs Kaggle vLLM vs Ollama cloud). Compare within a backend.

## Scoreboard
| Run | Backend | Model | Pass | Mean min | Cap stops | Empty patches | Decision |
| --- | --- | --- | --- | --- | --- | --- | --- |
| base (pinned) | local-mlx | E4B | 2/7 | 1.2 | 0 | 1 | baseline |
| FA-1 | local-mlx | E4B | 3/7 | 1.5 | 2 | 2 | discard (+1) |
| COMPACT-1 | local-mlx | E4B | 3/7 | 1.6 | 3 | 2 | discard (+1) |
| RF-1 | local-mlx | E4B | 2/7 | - | 4 | - | discard (0) |
| base 31B | cloud | 31B | 5/7 | 1.2 | 7 | 2 | baseline (31B, not a keep/discard target) |

## 31B cloud notes (easy set)
- Every run ended at the 20-call cap (7 of 7). The cap binds, not the time.
- Empty patches: fastapi_14616, fastapi_15589 (both never reached an edit).
- Passing 5: requests_7309, requests_7315, requests_7328, rich_2725, rich_3454.
- Mean 1.2 min per task on Ollama cloud. Not comparable to Kaggle minutes.

## Reference (Kaggle, mixed task sets, not the easy set)
| Run | Model | Pass | Mean min | max_time stops |
| --- | --- | --- | --- | --- |
| aider_flow | 31B vLLM | 8/40 | 6.35 | 9 |
| v4 | 31B vLLM | 7/40 | 6.46 | 16 |
| E4B base | E4B vLLM | 1/8, 1/8 | - | - |
| E4B aider | E4B vLLM | 1/16 | - | - |

## Runtime gate (31B submission)
Projected full run = 120 x (mean min + 0.5) / 60 h, must be < 10.5 h. aider_flow on Kaggle: ~13.7 h, invalid.
