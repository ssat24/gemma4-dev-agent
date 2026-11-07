# AutoML flow (small track + 31B check)

## 1. Whole loop

```
                 +------------------------------+
                 |  program.md  (HUMAN edits)   |
                 |  goal, objective, surface,   |
                 |  keep rule, gate, idea list  |
                 +--------------+---------------+
                                |  read first by every agent
                                v
   +----------------------------------------------------------+
   |  IDEA ROUND  (parallel, Haiku, read-only)                 |
   |   automl-idea-grandmaster  -> candidates/GM-n.diff        |
   |   automl-idea-failure      -> candidates/FA-n.diff        |
   |   automl-idea-contrarian   -> candidates/CT-n.diff        |
   |   each appends a 'proposed' row to ideas.tsv              |
   +----------------------------+-----------------------------+
                                |
                                v
   +----------------------------------------------------------+
   |  JUDGE  (Opus, planner agent, read-only)                  |
   |   weighs proposals + known risks, picks ONE candidate     |
   +----------------------------+-----------------------------+
                                |  one candidate
                                v
   +----------------------------------------------------------+
   |  RUNNER  (automl-runner, Haiku, serial)                   |
   |   automl.py <ID>                                          |
   |     1. copy bundles/base -> bundles/<ID>                  |
   |     2. patch -p1 candidate diff                           |
   |     3. run_local.py  (easy set, 7 tasks)  ---> EVAL       |
   |     4. compare to BASELINE_E4B_MLX.txt (pinned)           |
   |     5. KEEP if passes >= baseline + 2, else DISCARD       |
   |     6. append result row to ideas.tsv                     |
   +----------------------------+-----------------------------+
                                |
                                v
   +----------------------------------------------------------+
   |  RECORD                                                    |
   |   benchmark.md   scoreboard (human reads this)            |
   |   failures.md    why each task failed                     |
   +----------------------------------------------------------+
```

## 2. The eval (one task)

```
 run_local.py --backend <local-mlx | cloud>
        |
        |  per task, serial
        v
 notebooks/04-e4b-task.py   (BACKEND picks the model)
        |
        v
 notebooks/03-fast-loop.py  (BUNDLE_DIR = candidate bundle)
        |
        |  aider flow (SequentialAgent)
        v
   repo_mapper ----> architect ----> editor -----> submit_patch
   (read-only)      (no tools)      |  edits      |
                                    v            |
                                 verifier        |
                                 (check run)     |
                                        |        |
                                        v        v
                              grade: hidden tests on the patch
                                        |
                                        v
                 results.jsonl  +  logs/<task>.log
                                        |
                                        +--> monitor.record_task()
                                             (LangWatch, no-op without key)
```

Backends:

```
   local-mlx  -> ollama gemma4-e4b-mlx-32k   (laptop, E4B, cheap, serial)
   local      -> ollama gemma4-e4b-32k        (laptop, E4B GGUF)
   cloud      -> ollama.com gemma4:31b         (31B, cloud, the submission-size model)
```

## 3. The two checks

```
   SMALL TRACK (E4B, local)              BIG TRACK (31B, cloud)
   ---------------------------           ---------------------------
   keep rule: +2 over pinned baseline    gate: projected full run < 10.5 h
   proxy for prompt/config changes       measured, not projected, for finalists
   runs every candidate                  runs the best candidate only
```

## 4. Current state

```
   baseline (pinned)  E4B MLX   2 / 7    FA-1 3/7 discard   COMPACT-1 3/7 discard
   RF-1 2/7 discard
   31B base (cloud)   running, 2 done, 0 pass
```

## 5. Files

| file | who writes it | what it is |
| --- | --- | --- |
| program.md | human | the only steering file |
| ideas.tsv | idea agents, runner | one row per idea and result |
| candidates/*.diff | idea agents | one change each |
| bundles/<ID>/ | automl.py | the copy each candidate ran from |
| BASELINE_E4B_MLX.txt | human | pins the baseline run |
| benchmark.md | agents, human reads | scoreboard |
| failures.md | main session | why tasks failed |
| results/automl_small/ | run_local.py | raw runs (not committed) |
