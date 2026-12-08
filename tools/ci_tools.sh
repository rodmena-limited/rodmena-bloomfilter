#!/bin/sh
# What a job of .rodmena/ci.yml needs before it can call the Makefile.
#
#   ci_tools.sh PACKAGE...   install Debian packages (the house images have neither make nor clang)
#   ci_tools.sh --venv       .venv with what the suite imports, on the image's own interpreter
#
# apt runs as the guide of the CI says it must there (https://ci.rodmena.co.uk/llms.txt,
# "Execution environment"): root without its sandbox user, lists and cache under $TMPDIR.
set -eu
if [ "${1:-}" = "--venv" ]; then
    uv venv -q --python "$(command -v python3)" .venv
    uv pip install -q --python .venv/bin/python setuptools pytest hypothesis xxhash mypy
    .venv/bin/python -c "import sys; print('python', sys.version.split()[0])"
    exit 0
fi
[ "$#" -gt 0 ] || { echo "usage: ci_tools.sh PACKAGE... | --venv" >&2; exit 2; }
: "${TMPDIR:=/var/tmp}"
mkdir -p "$TMPDIR/apt/lists/partial" "$TMPDIR/apt/cache/archives/partial"
APT="-o APT::Sandbox::User=root -o Dir::State::Lists=$TMPDIR/apt/lists -o Dir::Cache=$TMPDIR/apt/cache"
# shellcheck disable=SC2086
apt-get $APT update -q
# shellcheck disable=SC2086
apt-get $APT install -y -q --no-install-recommends "$@"
for tool in "$@"; do
    case "$tool" in make|clang) "$tool" --version | head -1 ;; esac
done
