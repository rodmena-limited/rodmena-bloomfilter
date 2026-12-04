#!/usr/bin/env bash
# Install the built wheel into a fresh venv for one interpreter and run the
# suite against the INSTALLED copy (never the source tree).
# usage: tools/wheel_test.sh <python-version-or-path> [pytest args...]
set -euo pipefail
cd "$(dirname "$0")/.."
PYSPEC="$1"; shift
TAG="$(echo "$PYSPEC" | tr -c 'A-Za-z0-9.' '_')"
VENV=".venvs/$TAG"
rm -rf "$VENV"
uv venv -q --python "$PYSPEC" "$VENV"
PYBIN="$VENV/bin/python"
ABI="$("$PYBIN" -c 'import sys,sysconfig; print("cp%d%d%s" % (sys.version_info[0], sys.version_info[1], "t" if sysconfig.get_config_var("Py_GIL_DISABLED") else ""))')"
WHEEL="$(ls dist/rodmena_bloomfilter-*-"${ABI}"-*.whl 2>/dev/null | head -1 || true)"
if [ -z "$WHEEL" ]; then
    uv build -q --wheel --python "$PYBIN" --out-dir dist
    WHEEL="$(ls dist/rodmena_bloomfilter-*-"${ABI}"-*.whl | head -1)"
fi
uv pip install -q --python "$PYBIN" "$WHEEL" pytest hypothesis
# xxhash is the independent XXH3 implementation used by oracle tests; optional.
uv pip install -q --python "$PYBIN" xxhash 2>/dev/null || echo "NOTE: xxhash unavailable for $ABI; oracle tests will be NOT RUN"
# Prove the import resolves to the installed wheel before trusting any result.
LOC="$("$PYBIN" -c 'import rodmena_bloomfilter, os; print(os.path.realpath(rodmena_bloomfilter.__file__))')"
case "$LOC" in
    "$(realpath "$VENV")"/lib/*/site-packages/rodmena_bloomfilter/__init__.py) ;;
    *) echo "FAIL: package resolved to $LOC, not the installed wheel"; exit 1 ;;
esac
OUT="$("$PYBIN" -m pytest -p no:cacheprovider --basetemp="out/pytest-tmp-$TAG" "$@" 2>&1)" || { echo "$OUT" | tail -40; exit 1; }
echo "$OUT" | grep -q "needs the package imported from an installed wheel" && { echo "FAIL: wheel-only tests were skipped"; exit 1; }
echo "[$ABI] $(basename "$WHEEL"): $(echo "$OUT" | tail -1)"
