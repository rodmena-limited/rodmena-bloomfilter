#!/bin/sh
# Print the path of clang's shared ASan runtime, which an interpreter must load before an
# extension built with -shared-libasan. Prints nothing if clang has none.
#
#   asan_runtime.sh [CLANG]
#
# The file's name depends on how clang was packaged: libclang_rt.asan.so in a directory per
# target (Fedora, RHEL), libclang_rt.asan-x86_64.so in lib/linux (Debian). Asked for a file it
# does not have, clang prints the bare name back, so only an absolute path is taken.
set -eu
CLANG="${1:-clang}"
for name in libclang_rt.asan.so "libclang_rt.asan-$(uname -m).so"; do
    found="$("$CLANG" -print-file-name="$name")"
    case "$found" in
        /*) echo "$found"; exit 0 ;;
    esac
done
exit 0
