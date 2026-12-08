"""copy() and pickle (A6, A7) of every class."""
import copy
import pickle

import pytest

from rodmena_bloomfilter import (
    BlockedBloomFilter,
    BloomFilter,
    CorruptFilterError,
    CountingBloomFilter,
    ScalableBloomFilter,
    _ext,
)

CLASSES = [BloomFilter, BlockedBloomFilter, CountingBloomFilter, ScalableBloomFilter]
EVERY = pytest.mark.parametrize("cls", CLASSES, ids=["classic", "blocked", "counting", "scalable"])


def filled(cls, **kwargs):
    f = cls(300, 2.0**-7, seed=11, **kwargs)
    f.update(range(1000) if cls is ScalableBloomFilter else range(250))
    return f


def described(f):
    names = ("capacity", "seed", "fpr", "num_bits", "size_in_bytes", "closed")
    extra = ("initial_capacity", "kind", "num_stages") if type(f) is ScalableBloomFilter else ("concurrent", "readonly")
    return (type(f), f.to_bytes(), *(getattr(f, name) for name in names + extra))


@EVERY
def test_copy_is_an_equal_filter_of_its_own(cls):
    f = filled(cls)
    was = described(f)
    for twin in (f.copy(), copy.copy(f), copy.deepcopy(f), copy.deepcopy([f])[0]):
        assert twin is not f and described(twin) == was
        assert twin.add("only in the copy") is True and "only in the copy" not in f
        assert described(f) == was                         # the original was not touched
    fresh = f.copy()
    f.add("later")
    assert "later" not in fresh


@EVERY
@pytest.mark.parametrize("protocol", range(2, pickle.HIGHEST_PROTOCOL + 1))
def test_pickle_restores_an_equal_filter(cls, protocol):
    f = filled(cls)
    data = pickle.dumps(f, protocol)
    back = pickle.loads(data)
    assert back is not f and described(back) == described(f)
    assert back.add("after") is True and "after" not in f
    # The snapshot and a few names: nothing else travels. (Protocol 2 has no bytes type and spells
    # them as text, which takes up to twice the room.)
    assert len(data) < len(f.to_bytes()) * (2 if protocol == 2 else 1) + 200


@pytest.mark.parametrize("cls", [BloomFilter, BlockedBloomFilter], ids=["classic", "blocked"])
def test_copy_and_pickle_keep_the_concurrent_mode(cls):
    f = filled(cls, concurrent=True)
    for twin in (f.copy(), copy.deepcopy(f), pickle.loads(pickle.dumps(f))):
        assert twin.concurrent is True and described(twin) == described(f)
    assert filled(cls).copy().concurrent is False and pickle.loads(pickle.dumps(filled(cls))).concurrent is False


@pytest.mark.parametrize("cls", CLASSES[:3], ids=["classic", "blocked", "counting"])
def test_a_file_backed_filter_is_copied_into_memory_and_is_not_pickled(cls, tmp_path):
    f = cls.create(tmp_path / "f.rbf", 300, 2.0**-7, seed=11)
    f.update(range(250))
    reader = cls.open(tmp_path / "f.rbf", readonly=True)
    for handle in (f, reader):
        twin = handle.copy()
        assert type(twin) is cls and twin.to_bytes() == filled(cls).to_bytes() and twin.readonly is False
        assert twin.add("only in the copy") is True and "only in the copy" not in handle
        with pytest.raises(TypeError, match=r"^RBF_E_TYPE: a file-backed filter cannot be pickled") as caught:
            pickle.dumps(handle)
        assert type(caught.value) is TypeError
    f.close()
    # the file never saw the copies' key
    assert (tmp_path / "f.rbf").read_bytes()[128:] == filled(cls).to_bytes()[128:-8]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["f.rbf"]


@EVERY
def test_a_closed_filter_is_neither_copied_nor_pickled(cls):
    f = filled(cls)
    f.close()
    for attempt in (f.copy, lambda: copy.copy(f), lambda: copy.deepcopy(f), lambda: pickle.dumps(f)):
        with pytest.raises(ValueError, match=r"^RBF_E_CLOSED: filter is closed$"):
            attempt()


@EVERY
def test_what_a_pickle_names_rebuilds_our_classes_from_intact_snapshots_and_nothing_else(cls):
    f = filled(cls)
    function, arguments = f.__reduce__()
    assert function is _ext._unpickle and arguments == (cls, f.to_bytes(), False)
    assert described(function(*arguments)) == described(f)
    damaged = bytearray(f.to_bytes())
    damaged[200] ^= 1
    with pytest.raises(CorruptFilterError):
        _ext._unpickle(cls, bytes(damaged), False)
    with pytest.raises(CorruptFilterError):
        pickle.loads(pickle.dumps(f).replace(f.to_bytes(), bytes(damaged)))
    other = next(c for c in CLASSES if c is not cls)
    with pytest.raises(ValueError, match=r"^RBF_E_KIND: this snapshot holds a "):
        _ext._unpickle(other, f.to_bytes(), False)         # the class a pickle names must be the snapshot's
    for not_ours in (dict, object, bytes, 5, None):
        with pytest.raises(TypeError,
                           match=r"^RBF_E_TYPE: _unpickle\(\) rebuilds the filter classes of this library only"):
            _ext._unpickle(not_ours, f.to_bytes(), False)
    with pytest.raises(TypeError):
        _ext._unpickle(cls, f.to_bytes(), "yes")           # the mode is a bool
