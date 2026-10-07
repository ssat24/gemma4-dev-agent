# Common tasks. Run `make help`.
TASK ?= fastapi_15661

.PHONY: help install test check build serve eval

help:            ## list targets
	@grep -E '^[a-z]+:.*##' $(MAKEFILE_LIST) | sed 's/:.*##/ —/'

install:         ## editable install of src/gemma_agent + dev deps into .venv
	.venv/bin/python -m pip install -e '.[dev]'

test:            ## unit tests for src/
	.venv/bin/python -m pytest -q

check:           ## validate submission/ against harness rules
	scripts/check_submission.sh

build:           ## check + zip submission/ → build/submission.zip
	scripts/build_submission.sh

serve:           ## start llama.cpp with Gemma 4 31B GGUF
	scripts/serve_llama.sh

eval:            ## local eval on one task: make eval TASK=fastapi_15661
	scripts/run_local_eval.sh $(TASK)
