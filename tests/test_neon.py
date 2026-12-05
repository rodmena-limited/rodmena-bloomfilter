"""B7: the NEON kernels compile for aarch64. They are in no build and are not run (no aarch64
machine or emulator here); this keeps them from rotting until the aarch64 release."""
import pathlib
import shutil
import struct
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
CLANG = shutil.which("clang")
pytestmark = pytest.mark.skipif(CLANG is None or not (ROOT / "src" / "c").is_dir(),
                                reason="NOT RUN: needs clang and the source tree")
EM_AARCH64 = 183


def compile_for_aarch64(tmp_path, *extra):
    obj = tmp_path / "neon_check.o"
    # -fno-lax-vector-conversions: clang otherwise converts between vector types of one size silently.
    command = [CLANG, "--target=aarch64-linux-gnu", "-ffreestanding", "-std=gnu11", "-O2", "-Wall", "-Wextra",
               "-Werror", "-fno-lax-vector-conversions", f"-I{ROOT / 'src' / 'c'}", *extra, "-c",
               str(ROOT / "tests" / "c" / "neon_check.c"), "-o", str(obj)]
    return subprocess.run(command, capture_output=True, text=True, check=False), obj


def test_neon_kernels_compile_to_aarch64_code(tmp_path):
    done, obj = compile_for_aarch64(tmp_path)
    assert done.returncode == 0, done.stderr
    assert done.stderr == ""
    data = obj.read_bytes()
    assert data[:6] == b"\x7fELF\x02\x01"                               # 64-bit, little-endian
    assert struct.unpack_from("<H", data, 18)[0] == EM_AARCH64
    assert b"rbf_neon_check_add\0" in data and b"rbf_neon_check_contains\0" in data
    objdump = shutil.which("llvm-objdump")
    if objdump is not None:                                             # the kernels became vector code
        code = subprocess.run([objdump, "-d", str(obj)], capture_output=True, text=True, check=True).stdout
        assert code.count("ushl\tv") >= 4 and "mul\tv" in code and "bic\tv" in code


def test_control_a_wrong_vector_type_does_not_compile(tmp_path):
    done, obj = compile_for_aarch64(tmp_path, "-DRBF_NEON_CHECK_PLANTED")
    assert done.returncode != 0
    assert "incompatible type" in done.stderr and "rbf_neon_check_planted" not in done.stdout
    assert not obj.exists()


def test_the_neon_file_reaches_only_freestanding_headers_and_no_build_includes_it():
    text = (ROOT / "src" / "c" / "core" / "rbf_blocked_neon.c").read_text()
    includes = [line.split()[1] for line in text.splitlines() if line.startswith("#include")]
    assert includes == ["<arm_neon.h>", "<stddef.h>", "<stdint.h>", '"core/rbf_const.h"']
    const = (ROOT / "src" / "c" / "core" / "rbf_const.h").read_text()
    assert [line.split()[1] for line in const.splitlines() if line.startswith("#include")] == ["<stdint.h>"]
    users = [p.name for p in (ROOT / "src" / "c").rglob("*.[ch]") if "rbf_blocked_neon.c" in p.read_text()
             and p.name != "rbf_blocked_neon.c"]
    assert users == []
