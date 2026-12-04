# Developer entry points. Release builds go through `uv build` / cibuildwheel.
PY       ?= .venv/bin/python
CC_GCC   ?= gcc
CC_CLANG ?= clang
BASE     := -std=gnu11 -march=x86-64 -mtune=generic -Isrc/c -Itests/c -D_GNU_SOURCE -DRBF_TESTING=1
WARN     := -Wall -Wextra -Werror
# Test temp files stay inside the project: /tmp is on-access virus-scanned on the
# development machine, which stalls linking of sanitizer binaries for minutes.
TMP      := --basetemp=out/pytest-tmp
CSOURCES := $(shell find src/c tests/c -name '*.[ch]' -o -name '*.inc')

.PHONY: dev test test-c test-py gates coverage

# The dev build always recompiles: the same output file is shared with the
# coverage and sanitizer flavours, so a stale object would go unnoticed.
dev:
	RBF_BUILD=dev $(PY) setup.py -q build_ext --inplace --force

out/test_core: $(CSOURCES)
	@mkdir -p out
	$(CC_GCC) $(BASE) $(WARN) -O2 -g tests/c/test_main.c -o $@ -lm -lpthread

test-c: out/test_core
	out/test_core $(T)

test-py: dev
	PYTHONPATH=src $(PY) -m pytest $(TMP) $(T)

test: test-c test-py

# Static gates: line cap (Q5) and assertion density (Q3).
gates:
	$(PY) tools/check_lines.py
	$(PY) tools/assert_density.py

# Coverage (Q1), gcc -O0: C harness plus Python suite, merged per line.
coverage:
	@mkdir -p out/cov
	$(PY) tools/coverage_report.py --reset out/cov build/temp.cov
	$(CC_GCC) $(BASE) -O0 -g --coverage tests/c/test_main.c -o out/cov/test_core -lm -lpthread
	cd out/cov && ./test_core > test_core.log
	RBF_BUILD=coverage $(PY) setup.py -q build_ext --inplace --force --build-temp build/temp.cov
	PYTHONPATH=src $(PY) -m pytest -q -p no:cacheprovider $(TMP) > out/cov/pytest.log || (tail -20 out/cov/pytest.log; exit 1)
	$(PY) tools/coverage_report.py $(COVARGS) $$(find out/cov build/temp.cov -name '*.gcda')
