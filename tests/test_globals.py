"""SPEC 17 L13: the gate that reads the writable globals of the built extension (tools/check_globals.py).

The gate is shown to fail first: on a file with a counter of its own, on a stripped file, and on
the dev build, whose test hooks keep state that a release build must not have.
"""
import pathlib
import shutil
import subprocess
import sys
import sysconfig

import pytest

from rodmena_bloomfilter import _ext

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import check_globals  # noqa: E402

CC = shutil.which("cc") or shutil.which("gcc")
WITH_STATE = """
static int calls;
static const char *const names[] = {"a", "b"};
const char *name(int i) { calls++; return names[i & 1]; }
int count(void) { return calls; }
"""
WITHOUT_STATE = """
static const char *const names[] = {"a", "b"};
const char *name(int i) { return names[i & 1]; }
"""


def built(tmp_path, name, source):
    if CC is None:
        pytest.skip("NOT RUN: needs a C compiler")
    (tmp_path / f"{name}.c").write_text(source)
    out = tmp_path / f"{name}.so"
    subprocess.run([CC, "-shared", "-fPIC", "-O2", str(tmp_path / f"{name}.c"), "-o", str(out)], check=True)
    return str(out)


def test_a_counter_is_reported_and_a_table_of_constant_pointers_is_not(tmp_path):
    with_state = built(tmp_path, "with_state", WITH_STATE)
    assert [(name, section) for name, section, _ in check_globals.offenders(with_state)] == [("calls", ".bss")]
    assert check_globals.main(["check_globals.py", with_state]) == 1
    without = built(tmp_path, "without_state", WITHOUT_STATE)
    assert check_globals.offenders(without) == []
    assert check_globals.main(["check_globals.py", without]) == 0
    # the table is in the file, and it is the section that decides, not the name
    assert "names" in subprocess.run(["readelf", "-sW", without], capture_output=True, text=True, check=True).stdout


def test_a_stripped_file_cannot_pass(tmp_path):
    path = built(tmp_path, "stripped", WITH_STATE)
    subprocess.run(["strip", path], check=True)
    with pytest.raises(check_globals.Unreadable, match="no symbol table"):
        check_globals.offenders(path)
    assert check_globals.main(["check_globals.py", path]) == 2
    assert check_globals.main(["check_globals.py", str(tmp_path / "absent.so")]) == 2


def test_sections_that_are_read_only_after_loading_do_not_count():
    assert [check_globals.is_writable(name) for name in
            (".data", ".bss", ".tdata", ".tbss", ".data.rel.ro", ".data.rel.ro.local", ".rodata", ".text",
             ".bss.hot", ".data.local")] == [True, True, True, True, False, False, False, False, True, True]


def test_the_dev_build_fails_the_gate_for_its_test_hooks():
    if not _ext.build_info()["testing"]:
        pytest.skip("NOT RUN: this is a release build; the dev build is the control")
    # clang keeps a small struct as one symbol per member, "rbf_fault_state.0" and so on
    names = {name.split(".")[0] for name, _, _ in check_globals.offenders(_ext.__file__)}
    assert {"ext_pauses", "ext_detaches", "ext_called_back", "rbf_cpu_forced", "rbf_fault_state"} <= names
    # Three counters are added to only where a GIL and a mutex meet, CPython 3.13 and later with a GIL.
    # Elsewhere nothing writes them and clang leaves them out, as the ASan build for 3.11 showed on
    # 8 December, the first time the sanitizers ran on that version.
    if sys.version_info >= (3, 13) and not sysconfig.get_config_var("Py_GIL_DISABLED"):
        assert {"ext_attached_locks", "ext_stepped_out", "ext_unannounced"} <= names
    # and nothing but test state: the classes, tables and exception types are not globals
    counters = {"ext_pauses", "ext_detaches", "ext_attached_locks", "ext_stepped_out", "ext_called_back",
                "ext_unannounced", "ext_said_on"}
    assert not [name for name in names if name.startswith(("ext_", "names")) and name not in counters]


@pytest.mark.wheel
def test_the_release_extension_keeps_no_writable_global_outside_the_allow_list():
    assert not _ext.build_info()["testing"]
    kept = check_globals.writable_symbols(_ext.__file__)
    assert check_globals.offenders(_ext.__file__) == []
    assert {"ext_def", "rbf_registry", "rbf_temp_counter"} <= {name for name, _, _ in kept}


def test_the_classes_belong_to_the_module_and_cannot_be_subclassed_or_changed():
    import pickle

    import rodmena_bloomfilter
    heap_type, immutable_type = 1 << 9, 1 << 8                # Py_TPFLAGS_HEAPTYPE, Py_TPFLAGS_IMMUTABLETYPE
    for name in ("BloomFilter", "BlockedBloomFilter", "CountingBloomFilter", "ScalableBloomFilter"):
        cls = getattr(rodmena_bloomfilter, name)
        assert cls.__flags__ & heap_type and cls.__flags__ & immutable_type
        assert (cls.__module__, cls.__qualname__) == ("rodmena_bloomfilter", name)
        assert pickle.loads(pickle.dumps(cls)) is cls and getattr(_ext, name) is cls
        with pytest.raises(TypeError, match="not an acceptable base type"):
            type("Sub", (cls,), {})
        with pytest.raises(TypeError, match="immutable type"):
            cls.extra = 1
        with pytest.raises(AttributeError):
            cls(10).extra = 1
    assert type(rodmena_bloomfilter.BloomFilter(10)) is rodmena_bloomfilter.BloomFilter


def test_an_operand_that_is_not_one_of_our_filters_is_not_combined():
    from rodmena_bloomfilter import BloomFilter, CountingBloomFilter

    class Other:
        pass

    f = BloomFilter(10)
    for other in (1, None, b"x", Other(), Other, CountingBloomFilter(10)):
        for combine in (lambda a, b: a | b, lambda a, b: a & b, lambda a, b: b | a, lambda a, b: b & a):
            with pytest.raises(TypeError, match="unsupported operand"):
                combine(f, other)
    assert f.to_bytes() == BloomFilter(10).to_bytes()
