"""L12 (SPEC 17): WIRE_VERSION, and the floating-point flags the extension was compiled with."""
import re
import shutil
import subprocess

import pytest

import rodmena_bloomfilter
from rodmena_bloomfilter import BlockedBloomFilter, BloomFilter, CountingBloomFilter, ScalableBloomFilter, _ext

CLASSES = (BloomFilter, BlockedBloomFilter, CountingBloomFilter, ScalableBloomFilter)


def test_wire_version_is_one_and_is_exported():
    assert rodmena_bloomfilter.WIRE_VERSION == 1 and type(rodmena_bloomfilter.WIRE_VERSION) is int
    assert _ext.WIRE_VERSION == 1
    assert "WIRE_VERSION" in rodmena_bloomfilter.__all__


@pytest.mark.parametrize("cls", CLASSES, ids=lambda c: c.__name__)
def test_wire_version_is_the_version_field_of_a_fresh_snapshot(cls):
    data = cls(100).to_bytes()
    assert int.from_bytes(data[8:10], "little") == rodmena_bloomfilter.WIRE_VERSION
    assert data[:8] == b"RDMNBLM\x00"                    # the field read is the one after the magic


def recorded_switches(path):
    """The compiler command line recorded in an ELF file by -frecord-gcc-switches (gcc or clang)."""
    readelf = shutil.which("readelf")
    assert readelf is not None, "readelf is not installed"
    words = set()
    for name in (".GCC.command.line", ".LLVM.command.line"):
        out = subprocess.run([readelf, "-p", name, path], capture_output=True, text=True, check=False).stdout
        for line in re.findall(r"^\s*\[\s*[0-9a-f]+\]\s+(.*)$", out, flags=re.MULTILINE):
            words.update(line.split())
    return words


def test_the_switch_reader_reads_a_known_record(tmp_path):
    # Control: a file compiled here with a known switch, and one compiled without the record.
    cc = shutil.which("gcc") or shutil.which("cc")
    if cc is None:
        pytest.skip("NOT RUN: no C compiler here")
    src = tmp_path / "t.c"
    src.write_text("int rbf_t(void) { return 1; }\n")
    subprocess.run([cc, "-shared", "-fPIC", "-frecord-gcc-switches", "-ffp-contract=fast", str(src), "-o",
                    str(tmp_path / "with.so")], check=True)
    subprocess.run([cc, "-shared", "-fPIC", str(src), "-o", str(tmp_path / "without.so")], check=True)
    assert "-ffp-contract=fast" in recorded_switches(str(tmp_path / "with.so"))
    assert "-ffp-contract=off" not in recorded_switches(str(tmp_path / "with.so"))
    assert recorded_switches(str(tmp_path / "without.so")) == set()


def test_extension_was_compiled_with_contraction_off_and_without_fast_math():
    switches = recorded_switches(_ext.__file__)
    assert "-std=gnu11" in switches, f"no recorded command line in {_ext.__file__}"     # the record is there
    assert "-ffp-contract=off" in switches
    assert not [s for s in switches if s.startswith(("-ffast-math", "-Ofast", "-funsafe-math"))]
