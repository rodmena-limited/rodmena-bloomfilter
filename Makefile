# Developer entry points. Release builds go through `make wheels` (sdist -> cibuildwheel).
PY       ?= .venv/bin/python
CC_GCC   ?= gcc
CC_CLANG ?= clang
# Vendored headers are system headers: our warning and analyzer settings do not apply to them.
# OVERLAY: extra include flags searched before src/c (used to plant a defect for a tool self-test).
OVERLAY  ?=
BASE     := -std=gnu11 -ffp-contract=off -march=x86-64 -mtune=generic $(OVERLAY) -Isrc/c -isystem src/c/vendor -Itests/c -D_GNU_SOURCE -DRBF_TESTING=1
WARN     := -Wall -Wextra -Werror
SAN      := -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer
# The tests ask for impossible allocations on purpose and expect NULL, not a sanitizer abort.
SANOPT   := allocator_may_return_null=1
# Test temp files stay inside the project: /tmp is on-access virus-scanned on the
# development machine, which stalls linking of sanitizer binaries for minutes.
TMP      := --basetemp=out/pytest-tmp
# CPython's headers as system headers: findings inside them are not ours to fix.
PYINC    := -isystem $(shell $(PY) -c "import sysconfig; print(sysconfig.get_paths()['include'])")
CSOURCES := $(shell find src/c tests/c tests/fuzz -name '*.[ch]' -o -name '*.inc')

.PHONY: dev test test-c test-py gates lint coverage sanitize tsan gate4 tsan-py analyze valgrind mutate degenerate degenerate-c fuzz fuzz-control fuzz-pr fuzz-nightly sdist wheels

# The dev build always recompiles: the same output file is shared with the
# coverage and sanitizer flavours, so a stale object would go unnoticed.
dev:
	RBF_BUILD=dev $(PY) setup.py -q build_ext --inplace --force

out/test_core: $(CSOURCES)
	@mkdir -p out
	$(CC_GCC) $(BASE) $(WARN) -O2 -g tests/c/test_main.c -o $@ -lm -lpthread

# RBF_RACE_CONTROL: also run the control that must LOSE bits with a plain |= from 4 threads.
# It needs real parallelism, so it is not run under valgrind (one thread at a time) or TSan.
# RBF_STATS: also run the half-block coverage measurement (C7): 3.3e9 hashes, native speed only.
test-c: out/test_core
	RBF_RACE_CONTROL=1 RBF_STATS=1 out/test_core $(T)

test-py: dev
	PYTHONPATH=src $(PY) -m pytest $(TMP) $(T)

test: test-c test-py

# Static gates: line cap (Q5) and assertion density (Q3).
gates:
	$(PY) tools/check_lines.py
	$(PY) tools/assert_density.py

# Readable / Understandable: linter, and type stubs checked against the built module.
lint: dev
	uvx ruff check .
	PYTHONPATH=src $(PY) -m mypy.stubtest rodmena_bloomfilter

# Coverage (Q1), gcc -O0: C harness plus Python suite, merged per line.
coverage:
	@mkdir -p out/cov
	$(PY) tools/coverage_report.py --reset out/cov build/temp.cov
	$(CC_GCC) $(BASE) -O0 -g --coverage tests/c/test_main.c -o out/cov/test_core -lm -lpthread
	cd out/cov && RBF_TEST_TMP=$(CURDIR)/out ./test_core > test_core.log
	RBF_BUILD=coverage $(PY) setup.py -q build_ext --inplace --force --build-temp build/temp.cov
	PYTHONPATH=src $(PY) -m pytest -q -p no:cacheprovider $(TMP) > out/cov/pytest.log || (tail -20 out/cov/pytest.log; exit 1)
	$(PY) tools/coverage_report.py $(COVARGS) $$(find out/cov build/temp.cov -name '*.gcda')

# Q4: clang ASan + UBSan over the C harness and over the extension under pytest.
sanitize:
	@mkdir -p out
	$(CC_CLANG) $(BASE) $(WARN) -O1 -g $(SAN) tests/c/test_main.c -o out/test_core_asan -lm -lpthread
	ASAN_OPTIONS=$(SANOPT) out/test_core_asan > out/test_core_asan.log 2>&1 || (tail -30 out/test_core_asan.log; exit 1)
	@tail -1 out/test_core_asan.log
	RBF_BUILD=sanitize CC=$(CC_CLANG) $(PY) setup.py -q build_ext --inplace --force --build-temp build/temp.san
	@readelf -Ws --dyn-syms src/rodmena_bloomfilter/_ext.*.so | grep -q __asan_init \
	    || (echo "sanitize: the built extension is NOT instrumented"; exit 1)
	@rt="$$(sh tools/asan_runtime.sh $(CC_CLANG))"; \
	[ -n "$$rt" ] || { echo "sanitize: clang has no shared ASan runtime here"; exit 1; }; \
	echo "sanitize: preloading $$rt"; \
	LD_PRELOAD=$$rt ASAN_OPTIONS=detect_leaks=0:$(SANOPT) PYTHONPATH=src \
	    $(PY) -m pytest -p no:cacheprovider $(TMP) --ignore=tests/test_planted.py --ignore=tests/test_tools.py

# Q4: clang ThreadSanitizer over the C harness. The binding: tsan-py, below.
tsan:
	@mkdir -p out
	$(CC_CLANG) $(BASE) $(WARN) -O1 -g -fsanitize=thread tests/c/test_main.c -o out/test_core_tsan -lm -lpthread
	TSAN_OPTIONS=$(SANOPT) out/test_core_tsan > out/test_core_tsan.log 2>&1 || (tail -30 out/test_core_tsan.log; exit 1)
	@tail -1 out/test_core_tsan.log

# SPEC 17 L11, gate 4: 16 threads on shared filters and views, 10 s a scenario, on this interpreter.
GATE4_SECONDS ?= 10
gate4: dev
	PYTHONPATH=src $(PY) tools/gate4.py --seconds $(GATE4_SECONDS) --json out/gate4.json

# Gate 4 under ThreadSanitizer, in a free-threaded CPython built with it (tools/tsan_python.py
# build: once, about 20 minutes and 1.5 GB). First the two planted races must be reported. The
# second run takes the Blocked filter's scalar code: clang does not instrument the AVX2 code.
tsan-py:
	$(PY) tools/tsan_python.py ext
	$(PY) tools/tsan_python.py control
	$(PY) tools/tsan_python.py run tools/gate4.py --seconds $(GATE4_SECONDS)
	$(PY) tools/tsan_python.py run tools/gate4.py --seconds $(GATE4_SECONDS) --scalar --only writers-blocked writers-blocked-concurrent scalable-blocked churn-blocked views

# Q4: static analysis. Any analyzer output at all is a failure.
# The code base is one translation unit built from #included .c files. By default the
# analyzer only starts from functions written in the main file, and clang-tidy hides
# findings in included files, so both would look at almost nothing here: ANALYZE and
# TIDY turn that off. tests/test_planted.py plants a bug in an included file of the
# core and of the binding and requires this target to fail (slow tier).
ANALYZE := $(CC_CLANG) --analyze -Xclang -analyzer-output=text -Xclang -analyzer-opt-analyze-headers
TIDY    := clang-tidy --quiet --header-filter='(src/c/(core|ext)|tests/c)/' \
           --extra-arg=-Xclang --extra-arg=-analyzer-opt-analyze-headers
analyze:
	@mkdir -p out
	$(ANALYZE) $(BASE) tests/c/test_main.c -o out/analyze.plist 2> out/analyze.log
	@if [ -s out/analyze.log ]; then cat out/analyze.log; exit 1; fi
	$(TIDY) tests/c/test_main.c -- $(BASE)
	$(ANALYZE) $(BASE) $(PYINC) src/c/ext/_ext.c -o out/analyze_ext.plist 2> out/analyze_ext.log
	@if [ -s out/analyze_ext.log ]; then cat out/analyze_ext.log; exit 1; fi
	$(TIDY) src/c/ext/_ext.c -- $(BASE) $(PYINC)
	@echo "analyze: clang --analyze and clang-tidy report nothing (core and binding)"

# Q4: valgrind over the C harness. valgrind runs one thread at a time; with its default
# scheduling a writer thread can finish before any reader gets a turn (seen in 2 of 18 full
# runs: reads = 3), which fails the reader/writer tests' own "the readers really read" check.
# --fair-sched=yes hands the turn round in order (0 of 45 runs).
valgrind: out/test_core
	valgrind -q --fair-sched=yes --leak-check=full --error-exitcode=9 out/test_core > out/valgrind.log 2>&1 || (tail -30 out/valgrind.log; exit 1)
	@tail -1 out/valgrind.log

# Q2: mutation testing.
mutate:
	$(PY) tools/mutate.py $(MUTARGS)

# Deliberately broken builds of the extension must fail named tests (full tier).
degenerate:
	$(PY) tools/degenerate.py $(DEGARGS)

degenerate-c:
	$(PY) tools/degenerate_c.py $(DEGARGS)

# H7: coverage-guided fuzzing of the decoders (clang libFuzzer + ASan + UBSan). RBF_SANITIZE:
# filters come from malloc, so the sanitizer sees a probe that leaves one.
FUZZFLAGS := $(BASE) $(WARN) -O1 -g -fsanitize=fuzzer,address,undefined -fno-sanitize-recover=all -DRBF_SANITIZE=1
out/fuzz/fuzz_raw: $(CSOURCES)
	@mkdir -p out/fuzz
	$(CC_CLANG) $(FUZZFLAGS) tests/fuzz/fuzz_decode.c -o $@

out/fuzz/fuzz_sealed: $(CSOURCES)
	@mkdir -p out/fuzz
	$(CC_CLANG) $(FUZZFLAGS) -DRBF_FUZZ_SEALED=1 tests/fuzz/fuzz_decode.c -o $@

out/fuzz/fuzz_fields: $(CSOURCES)
	@mkdir -p out/fuzz
	$(CC_CLANG) $(FUZZFLAGS) -DRBF_FUZZ_FIELDS=1 tests/fuzz/fuzz_decode.c -o $@

out/fuzz/fuzz_view: $(CSOURCES)
	@mkdir -p out/fuzz
	$(CC_CLANG) $(FUZZFLAGS) tests/fuzz/fuzz_view.c -o $@

out/fuzz/fuzz_var: $(CSOURCES)
	@mkdir -p out/fuzz
	$(CC_CLANG) $(FUZZFLAGS) tests/fuzz/fuzz_var.c -o $@

out/fuzz/seeds: $(CSOURCES)
	@mkdir -p out/fuzz
	$(CC_CLANG) $(BASE) $(WARN) -O1 -g -DRBF_FUZZ_SEEDS=1 tests/fuzz/fuzz_decode.c -o $@

# FUZZ_SECONDS per harness: 120 at milestone tier, 900 at full tier.
FUZZ_SECONDS ?= 120
fuzz:
	$(PY) tools/fuzz.py run --seconds $(FUZZ_SECONDS)

# H8: planted decoder defects must be found, each by its harness, within its budget.
fuzz-control:
	$(PY) tools/fuzz.py control $(FUZZARGS)

# SPEC 17 L16, as CI runs it. Each first shows that planted defects are found: one per harness
# before the 60 s of fuzz-pr, all of them before the 3600 s of fuzz-nightly. Both start from the
# committed corpus. fuzz-nightly adds what the run learned to tests/fuzz/corpus/ for a person to commit.
fuzz-pr:
	$(PY) tools/fuzz.py control --one-per-harness
	$(PY) tools/fuzz.py run --seconds 60

fuzz-nightly:
	$(PY) tools/fuzz.py control
	$(PY) tools/fuzz.py run --seconds 3600 --keep

# Release artifacts. Wheels are built FROM THE SDIST, never from the working
# tree: the tree may hold stale build output, and this proves the sdist is complete.
sdist:
	uv build -q --sdist --out-dir dist

# TMPDIR: cibuildwheel unpacks the sdist into the temp dir and podman must be able
# to chdir there; rootless podman on this machine cannot see directories under /tmp.
wheels: sdist
	@mkdir -p out/tmp
	TMPDIR=$(CURDIR)/out/tmp uvx --python 3.13 cibuildwheel==4.3.5 --platform linux --output-dir wheelhouse $$(ls -t dist/rodmena_bloomfilter-*.tar.gz | head -1)
