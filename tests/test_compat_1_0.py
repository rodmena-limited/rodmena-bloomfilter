"""What release 1.0.0 wrote is read by this build (SPEC 17 L19).

tests/fixtures/compat_1_0_0/ was written by rodmena-bloomfilter 1.0.0 installed from PyPI
(tools/gen_compat.py, whose manifest.json names the wheel's extension by its RECORD hash). For six
filters it holds the snapshot of to_bytes(), the file of save(), two pickles and, for the classes
that have create(), the live file. This build must read each, find every key, and write the same
bytes again. It must also build the same bytes from the same keys by itself.

Not shown here: 1.0.0 reading what this build writes. A snapshot is the same bytes in both, as
asserted below; for pickles and live files that direction is not promised.
"""
import hashlib
import json
import pathlib
import pickle
import shutil

import pytest

import rodmena_bloomfilter
from rodmena_bloomfilter import CountingBloomFilter, FilterView, ScalableBloomFilter

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures" / "compat_1_0_0"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text())
# name: (class, positional arguments, keyword arguments), as in tools/gen_compat.py
SHAPES = {
    "classic": ("BloomFilter", (500, 0.01), {"seed": 7}),
    "classic-concurrent": ("BloomFilter", (500, 0.01), {"seed": 7, "concurrent": True}),
    "blocked": ("BlockedBloomFilter", (500, 0.001), {"seed": 7}),
    "counting": ("CountingBloomFilter", (500, 0.01), {"seed": 7}),
    "scalable-classic": ("ScalableBloomFilter", (20, 0.01), {"seed": 7}),
    "scalable-blocked": ("ScalableBloomFilter", (20, 0.01), {"seed": 7, "kind": "blocked"}),
}
LIVE = [name for name in SHAPES if not name.startswith("scalable")]
REMOVED = slice(40, 60)


def keys():
    """The key list of tools/gen_compat.py, repeated here so this test needs nothing but the fixtures."""
    out = [b"", "", 0, -1, 2**63 - 1, -2**63, 2**70, "é€\U0001f600", b"\x00" * 300]
    out += [(i * 7919, f"key-{i}", i.to_bytes(3, "little") * (i % 5 + 1))[i % 3] for i in range(1, 192)]
    return out


def kept(name):
    """The keys the filter of 1.0.0 still holds for certain: a Counting filter had 20 taken out."""
    return keys()[:REMOVED.start] + keys()[REMOVED.stop:] if name == "counting" else keys()


def cls_of(name):
    return getattr(rodmena_bloomfilter, SHAPES[name][0])


def read(name, suffix):
    return (FIXTURES / f"{name}.{suffix}").read_bytes()


def test_the_fixtures_are_the_files_release_1_0_0_wrote():
    assert MANIFEST["written_by"] == "rodmena-bloomfilter 1.0.0 from PyPI"
    record_hash = MANIFEST["extension"]["record_hash"]
    assert record_hash.startswith("sha256=") and len(record_hash) == 50
    on_disk = {path.name for path in FIXTURES.iterdir()} - {"manifest.json"}
    assert on_disk == set(MANIFEST["files"]) and len(on_disk) == 28
    assert {name: hashlib.sha256((FIXTURES / name).read_bytes()).hexdigest() for name in on_disk} == {
        name: entry["sha256"] for name, entry in MANIFEST["files"].items()}
    assert MANIFEST["keys"] == len(keys()) == 200
    assert MANIFEST["keys_sha256"] == hashlib.sha256(repr(keys()).encode()).hexdigest()
    assert {name.rsplit(".", 1)[0] for name in on_disk} == set(SHAPES)
    assert sorted(name for name in on_disk if name.endswith(".live")) == sorted(f"{name}.live" for name in LIVE)
    assert rodmena_bloomfilter.WIRE_VERSION == 1    # the reader is not the writer: 1.0.0 has no such name


@pytest.mark.parametrize("name", list(SHAPES))
def test_a_snapshot_of_1_0_0_loads_holds_its_keys_and_is_written_back_byte_for_byte(name):
    snapshot = read(name, "snapshot")
    f = cls_of(name).from_bytes(snapshot)
    assert f.contains_many(kept(name)) == [True] * len(kept(name))
    assert f.to_bytes() == snapshot
    assert f.seed == 7
    assert (f.initial_capacity if isinstance(f, ScalableBloomFilter) else f.capacity) == SHAPES[name][1][0]
    view = FilterView(snapshot)
    assert view.contains_many(kept(name)) == [True] * len(kept(name))
    assert (view.kind, view.seed, view.capacity) == (name.split("-")[0], 7, f.capacity)
    if name == "counting":
        assert sum(f.contains_many(keys()[REMOVED])) < 20              # and what was taken out is not all there


@pytest.mark.parametrize("name", list(SHAPES))
def test_this_build_makes_the_bytes_1_0_0_made_from_the_same_keys(name):
    _, args, kwargs = SHAPES[name]
    f = cls_of(name)(*args, **kwargs)
    assert f.update(keys()) > 150
    if isinstance(f, CountingBloomFilter):
        assert [f.remove(key) for key in keys()[REMOVED]] == [True] * 20
    assert f.to_bytes() == read(name, "snapshot")
    assert cls_of(name)(*args, **kwargs).to_bytes() != read(name, "snapshot")


@pytest.mark.parametrize("name", list(SHAPES))
def test_a_file_saved_by_1_0_0_is_loaded(name, tmp_path):
    path = shutil.copy(FIXTURES / f"{name}.saved", tmp_path / "saved.rbf")
    f = cls_of(name).load(path)
    assert f.to_bytes() == read(name, "snapshot") == read(name, "saved")
    f.save(tmp_path / "again.rbf")
    assert (tmp_path / "again.rbf").read_bytes() == read(name, "saved")


@pytest.mark.parametrize("suffix", ["pickle", "pickle2"])
@pytest.mark.parametrize("name", list(SHAPES))
def test_a_pickle_of_1_0_0_is_loaded(name, suffix):
    f = pickle.loads(read(name, suffix))            # the fixture is ours: written by gen_compat.py, hash checked above
    assert type(f) is cls_of(name) and f.to_bytes() == read(name, "snapshot")
    assert f.contains_many(kept(name)) == [True] * len(kept(name))
    if not isinstance(f, ScalableBloomFilter):
        assert f.concurrent is bool(SHAPES[name][2].get("concurrent"))
    again = pickle.loads(pickle.dumps(f))
    assert again.to_bytes() == f.to_bytes()
    assert f.add("a key 1.0.0 never saw") is True and f.to_bytes() != read(name, "snapshot")


@pytest.mark.parametrize("name", LIVE)
def test_a_live_file_of_1_0_0_is_opened_read_and_written(name, tmp_path):
    path = shutil.copy(FIXTURES / f"{name}.live", tmp_path / "live.rbf")
    cls = cls_of(name)
    f = cls.open(path, readonly=True)
    assert f.contains_many(kept(name)) == [True] * len(kept(name))
    assert f.to_bytes() == read(name, "snapshot")
    f.close()
    assert pathlib.Path(path).read_bytes() == read(name, "live")       # reading changed nothing
    f = cls.open(path, **{key: value for key, value in SHAPES[name][2].items() if key == "concurrent"})
    assert f.to_bytes() == read(name, "snapshot")
    assert f.add("a key 1.0.0 never saw") is True
    f.close()
    f = cls.open(path, readonly=True)
    assert "a key 1.0.0 never saw" in f and f.contains_many(kept(name)) == [True] * len(kept(name))
    f.close()
    assert pathlib.Path(path).read_bytes() != read(name, "live")
