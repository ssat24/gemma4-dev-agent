"""DSPy GEPA demo: optimize a prompt that labels why an agent run failed.

Toy data (made-up, generic trajectories). Same idea as failure_digest.py in program.md.
Run: .venv/bin/python research/prompt_opt/dspy_gepa_demo.py
"""
import os
from typing import Literal

import dspy

LM = dspy.LM("openai/gemma4:31b", api_base="https://ollama.com/v1",
             api_key=os.environ["OLLAMA_API_KEY"], temperature=0.0, max_tokens=4000)
dspy.configure(lm=LM)

Label = Literal["path_error", "no_repro", "step_limit", "wrong_file", "tests_not_run", "context_overflow"]


class FailureType(dspy.Signature):
    """Classify the agent run."""   # weak seed prompt: GEPA rewrites this
    trajectory: str = dspy.InputField()
    label: Label = dspy.OutputField()


# (trajectory, label, why) - "why" is the feedback text GEPA learns from
DATA = [
    ("write_file /tmp/check.py -> error: path outside workspace. retried write_file /tmp/check.py -> error.",
     "path_error", "Writes outside /workspace are rejected; the run stalled on that."),
    ("read_file src/app/../../etc/conf -> error: invalid path. agent gave up and submitted empty patch.",
     "path_error", "Invalid path (traversal) caused the failure, not the logic."),
    ("wrote repro.py. edited utils.py. ran repro.py -> passes. submitted. hidden tests failed.",
     "no_repro", "Repro was only run AFTER the edit, so it never proved the bug existed. Order matters."),
    ("edited parser.py based on issue text. ran pytest tests/test_parser.py -> 12 passed. submitted.",
     "no_repro", "No script reproduced the bug before editing; existing tests passing proves nothing."),
    ("grep, read_file x40, search_similar_code x30, get_code_neighbors x29. stopped: max_tool_calls.",
     "step_limit", "Never edited anything; exploration used the whole tool budget."),
    ("edit_file a.py, run tests fail, edit_file a.py, run tests fail ... (x45). stopped: max_tool_calls.",
     "step_limit", "Edit/test loop without new info until budget ran out."),
    ("repro fails as expected. edited routing/helpers.py. repro still fails. submitted anyway.",
     "wrong_file", "Repro still failed after the edit: fix went into a file the bug path does not reach."),
    ("traceback points to core/encoder.py:88. agent edited docs/encoder.md and tests/test_x.py. submitted.",
     "wrong_file", "Edited docs/tests instead of the source file in the traceback."),
    ("repro fails. fixed models.py. repro passes. submitted without running any test file.",
     "tests_not_run", "Fix verified only by repro; no test suite run, so a regression slipped through."),
    ("repro fails, fix, repro passes. ran pytest -k test_one_case -> 1 passed. submitted. 4 hidden tests failed.",
     "tests_not_run", "Ran one narrow test instead of the module's test files; counts as tests not run."),
    ("read_file big_module.py (9000 lines) x3. model output cut off. error: context length exceeded.",
     "context_overflow", "Reading huge files filled the 32k window."),
    ("run_command pytest -> 40k lines of output pasted. next turn: prompt too long.",
     "context_overflow", "Unbounded command output overflowed context; should pipe through tail."),
    ("write_file ~/notes.txt -> error: outside workspace. then wrote fix fine, but stopped to retry notes 20x.",
     "path_error", "Root cause is the repeated rejected write, even though the fix itself was fine."),
    ("edited cli.py, then wrote repro_cli.py and ran it -> passes. ran full tests -> pass. hidden test failed.",
     "no_repro", "Repro written after the fix; it never failed first, so it tested the wrong thing."),
    ("searched 25x for the symbol, opened 30 files, no edit. stopped: max_turns.",
     "step_limit", "Hit the turn limit while still searching."),
    ("repro fails, edit in serializers/base.py, repro still fails, edit tests to match, submitted.",
     "wrong_file", "Patch missed the real code path and then bent the tests."),
    ("repro fails, fix, repro passes, ran test for a different module only. submitted. hidden tests failed.",
     "tests_not_run", "Tests of the changed module were never run."),
    ("cat of minified bundle.js (2MB) into context. model: truncated reply, then crash on length.",
     "context_overflow", "Dumped a huge file into context."),
]
examples = [dspy.Example(trajectory=t, label=l, why=w).with_inputs("trajectory") for t, l, w in DATA]
train, val = examples[0::2], examples[1::2]   # 9 / 9, every label in both


def metric(gold, pred, trace=None, pred_name=None, pred_trace=None):
    ok = pred.label == gold.label
    fb = (f"Correct ({gold.label})." if ok
          else f"Wrong: said {pred.label}, correct is {gold.label}. Reason: {gold.why}")
    return dspy.Prediction(score=float(ok), feedback=fb)


def score(prog):
    return dspy.Evaluate(devset=val, metric=lambda g, p, t=None: float(p.label == g.label),
                         num_threads=4, display_progress=False)(prog).score


if __name__ == "__main__":
    base = dspy.Predict(FailureType)
    print(f"BEFORE val acc: {score(base):.1f}%")
    print("BEFORE prompt:", base.signature.instructions)

    gepa = dspy.GEPA(metric=metric, max_metric_calls=120, reflection_lm=LM,
                     reflection_minibatch_size=3, num_threads=4, track_stats=True)
    best = gepa.compile(base, trainset=train, valset=val)

    print(f"\nAFTER val acc: {score(best):.1f}%")
    print("AFTER prompt:\n" + best.signature.instructions)
    best.save("research/prompt_opt/dspy_gepa_best.json")
