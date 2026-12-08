"""Build script for the rodmena_bloomfilter C extension.

RBF_BUILD selects the build flavour:
  release   (default) optimised, no test hooks
  dev       optimised, warnings are errors, test hooks compiled in
  coverage  -O0 with gcov instrumentation, test hooks compiled in
  sanitize  ASan + UBSan (use CC=clang), test hooks compiled in
  tsan      ThreadSanitizer (CC=clang, and an interpreter built with it: tools/tsan_python.py),
            test hooks compiled in

RBF_OVERLAY, if set, is a directory searched for sources before src/c. Only the
test tooling uses it, to build a deliberately broken extension without touching
the tree (tools/degenerate.py).
"""
import os
import platform
from pathlib import Path

from setuptools import Extension, setup
from setuptools.command.build_ext import build_ext

ROOT = Path(__file__).parent
CSRC = ROOT / "src" / "c"
MODE = os.environ.get("RBF_BUILD", "release")

depends = sorted(
    str(p.relative_to(ROOT))
    for p in CSRC.rglob("*")
    if p.suffix in {".c", ".h", ".inc"} and p.name != "_ext.c"
)

# Vendored headers are included as system headers: -Werror is for our code, not theirs.
# -ffp-contract=off: no fused multiply-add, so the estimates do not depend on the compiler's
# choice (REQ-SYS-010 of the lake kernel). No stored byte depends on floating point at all.
# -frecord-gcc-switches: the command line goes into the .so, where tests/test_wire.py reads it.
cflags = ["-std=gnu11", "-fvisibility=hidden", "-ffp-contract=off", "-frecord-gcc-switches", "-isystem", "src/c/vendor"]
ldflags = []
macros = []
if platform.machine() in {"x86_64", "AMD64"}:
    # Pin the baseline: local compilers default to a newer one than the
    # manylinux image, which would hide build failures until release.
    cflags += ["-march=x86-64", "-mtune=generic"]

if MODE == "release":
    cflags += ["-O3"]
elif MODE == "dev":
    cflags += ["-O3", "-Wall", "-Wextra", "-Werror"]
    macros += [("RBF_TESTING", "1")]
elif MODE == "coverage":
    cflags += ["-O0", "-g", "--coverage"]
    ldflags += ["--coverage"]
    macros += [("RBF_TESTING", "1")]
elif MODE == "sanitize":
    san = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-fno-sanitize-recover=undefined"]
    cflags += ["-O1", "-g", *san]
    ldflags += [*san, "-shared-libasan"]
    macros += [("RBF_TESTING", "1"), ("RBF_SANITIZE", "1")]
elif MODE == "tsan":
    cflags += ["-O1", "-g", "-fsanitize=thread", "-fno-omit-frame-pointer"]
    ldflags += ["-fsanitize=thread"]
    macros += [("RBF_TESTING", "1")]
else:
    raise SystemExit(f"unknown RBF_BUILD={MODE!r}")

class BuildExt(build_ext):
    """Always recompile.

    Object files left in build/ may come from another flavour (a dev build with
    test hooks), another compiler or another libc: cibuildwheel copies the whole
    project, build/ included, into its containers. Reusing them once put test
    hooks into a release wheel. The extension is one translation unit, so a
    forced rebuild costs a few seconds.
    """

    def finalize_options(self):
        super().finalize_options()
        self.force = True

    def run(self):
        # build/lib* is keyed by platform but not by libc, so a glibc build and a
        # musl build share it; everything in it is zipped into the wheel. Remove
        # extension binaries that this build does not produce (this once shipped
        # a stale glibc .so inside a musllinux wheel).
        lib = Path(self.build_lib)
        expected = {Path(p).resolve() for p in self.get_outputs()}
        if lib.is_dir():
            for stale in lib.rglob("*.so"):
                if stale.resolve() not in expected:
                    stale.unlink()
        super().run()


setup(
    cmdclass={"build_ext": BuildExt},
    ext_modules=[
        Extension(
            "rodmena_bloomfilter._ext",
            sources=["src/c/ext/_ext.c"],
            depends=depends,
            include_dirs=[*filter(None, [os.environ.get("RBF_OVERLAY")]), "src/c"],
            define_macros=macros,
            extra_compile_args=cflags,
            extra_link_args=ldflags,
            libraries=["m"],  # log1p and pow, for the estimates of rbf_stats.c
        )
    ]
)
