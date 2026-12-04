PYTHON ?= python

.PHONY: run test evaluate benchmark
run:
	$(PYTHON) run.py demo

test:
	$(PYTHON) -m unittest discover -s tests -v

evaluate:
	$(PYTHON) run.py evaluate

benchmark:
	$(PYTHON) run.py benchmark
