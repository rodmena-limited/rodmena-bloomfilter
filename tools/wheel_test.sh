#!/usr/bin/env bash
# Install the built wheel into a fresh venv for one interpreter and run the
# suite against the INSTALLED copy (never the source tree).
# usage: tools/wheel_test.sh <python-version-or-path> [pytest args...]
set -euo pipefail
cd "$(dirname "$0")/.."
PYSPEC="$1"; shift
TAG="$(echo "$PYSPEC" | tr -c 'A-Za-z0-9.' '_')"
VENV=".venvs/$TAG"
uv venv -q --clear --python "$PYSPEC" "$VENV"
PYBIN="$VENV/bin/python"
ABI="$("$PYBIN" -c 'import sys,sysconfig; print("cp%d%d%s" % (sys.version_info[0], sys.version_info[1], "t" if sysconfig.get_config_var("Py_GIL_DISABLED") else ""))')"
# Always build now, sdist first and the wheel from that sdist: a wheel left over
# from an earlier build would test old code and report it as current.
WHEELDIR="out/wheels/$ABI"
mkdir -p "$WHEELDIR"
STAMP="out/wheels/.stamp-$ABI"
touch "$STAMP"
uv build -q --python "$PYBIN" --out-dir "$WHEELDIR"
WHEEL="$(find "$WHEELDIR" -name "rodmena_bloomfilter-*-${ABI}-*.whl" -newer "$STAMP" | head -1)"
if [ -z "$WHEEL" ]; then echo "FAIL: no fresh $ABI wheel was produced"; exit 1; fi
uv pip install -q --python "$PYBIN" "$WHEEL" pytest hypothesis
# xxhash is the independent XXH3 implementation used by oracle tests; optional.
uv pip install -q --python "$PYBIN" xxhash 2>/dev/null || echo "NOTE: xxhash unavailable for $ABI; oracle tests will be NOT RUN"
# Prove the import resolves to the installed wheel before trusting any result.
LOC="$("$PYBIN" -c 'import rodmena_bloomfilter, os; print(os.path.realpath(rodmena_bloomfilter.__file__))')"
case "$LOC" in
    "$(realpath "$VENV")"/lib/*/site-packages/rodmena_bloomfilter/__init__.py) ;;
    *) echo "FAIL: package resolved to $LOC, not the installed wheel"; exit 1 ;;
esac
# The whole output is kept: the tail of a failed run is its list of skips, not its failure.
LOG="out/wheels/pytest-$ABI.log"
OUT="$("$PYBIN" -m pytest -p no:cacheprovider --basetemp="out/pytest-tmp-$TAG" "$@" 2>&1)" || {
    echo "$OUT" > "$LOG"; echo "$OUT" | grep -E '^(E  |FAILED|ERROR)' | head -30; echo "full output: $LOG"; echo "$OUT" | tail -1; exit 1; }
echo "$OUT" | grep -q "needs the package imported from an installed wheel" && { echo "FAIL: wheel-only tests were skipped"; exit 1; }
echo "[$ABI] $(basename "$WHEEL"): $(echo "$OUT" | tail -1)"
