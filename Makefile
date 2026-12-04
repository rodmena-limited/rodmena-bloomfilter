# Developer entry points. Release builds go through `python -m build` / cibuildwheel.
PY      ?= .venv/bin/python
CC_GCC  ?= gcc
CC_CLANG?= clang
BASE    := -std=gnu11 -march=x86-64 -mtune=generic -Isrc/c -Itests/c -D_GNU_SOURCE -DRBF_TESTING=1
WARN    := -Wall -Wextra -Werror
OUT     := out

.PHONY: dev test test-c test-py lint lines clean

dev:
	RBF_BUILD=dev $(PY) setup.py -q build_ext --inplace

$(OUT)/test_core: tests/c/*.c tests/c/*.h $(shell find src/c -name '*.[ch]' -o -name '*.inc')
	@mkdir -p $(OUT)
	$(CC_GCC) $(BASE) $(WARN) -O2 -g tests/c/test_main.c -o $@ -lm -lpthread

test-c: $(OUT)/test_core
	$(OUT)/test_core $(T)

test-py: dev
	PYTHONPATH=src $(PY) -m pytest $(T)

test: test-c test-py

lines:
	$(PY) tools/check_lines.py

clean:
	rm -rf build dist wheelhouse $(OUT) src/*.egg-info src/rodmena_bloomfilter/*.so .pytest_cache
	find . -name '*.gcno' -o -name '*.gcda' | xargs -r rm -f
