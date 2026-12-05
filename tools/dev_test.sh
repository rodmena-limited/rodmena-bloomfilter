#!/usr/bin/env bash
# Build the DEV flavour (test hooks compiled in) for one interpreter and run the
# suite against it from the source tree. This is how code that is only reachable
# through test hooks gets exercised on interpreters other than the main one;
# release wheels are tested by tools/wheel_test.sh.
# usage: tools/dev_test.sh <python-version-or-path> [pytest args...]
set -euo pipefail
cd "$(dirname "$0")/.."
PYSPEC="$1"; shift
TAG="dev-$(printf '%s' "$PYSPEC" | tr -c 'A-Za-z0-9.' '_')"
VENV=".venvs/$TAG"
uv venv -q --clear --python "$PYSPEC" "$VENV"
PYBIN="$VENV/bin/python"
uv pip install -q --python "$PYBIN" setuptools pytest hypothesis
uv pip install -q --python "$PYBIN" xxhash 2>/dev/null || echo "NOTE: xxhash unavailable; reference-model tests will be NOT RUN"
RBF_BUILD=dev "$PYBIN" setup.py -q build_ext --inplace --force --build-temp "build/temp.$TAG" 2>/dev/null
HOOKS="$(PYTHONPATH=src "$PYBIN" -c 'from rodmena_bloomfilter import _ext; print(_ext.build_info()["testing"])')"
if [ "$HOOKS" != "True" ]; then echo "FAIL: the build for $PYSPEC has no test hooks"; exit 1; fi
LOG="out/pytest-dev-$TAG.log"
OUT="$(PYTHONPATH=src "$PYBIN" -m pytest -p no:cacheprovider --basetemp="out/pytest-tmp-$TAG" "$@" 2>&1)" || {
    echo "$OUT" > "$LOG"; echo "$OUT" | grep -E '^(E  |FAILED|ERROR)' | head -30; echo "full output: $LOG"; echo "$OUT" | tail -1; exit 1; }
echo "[$("$PYBIN" -c 'import sys; print(sys.version.split()[0])') dev] $(echo "$OUT" | tail -1)"
