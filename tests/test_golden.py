"""L2 (SPEC 17): what every build writes for the four committed filters, byte for byte.

These tests read the fixtures and call the library, nothing else: no reference model, no
generator, no third-party package. They are on the must-run list (tests/must_run.txt), so a run
that skips one of them fails. In 1.0.0 the Blocked one needed the PyPI xxhash package and was
skipped in every wheel container.
"""
import pathlib

import pytest

from rodmena_bloomfilter import BlockedBloomFilter, BloomFilter, CountingBloomFilter, ScalableBloomFilter

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures"
SEED = 0x1122334455667788


def golden_keys():
    """The key list of tools/gen_golden.py (tests/test_snapshot.py checks the two are the same)."""
    out = [b"", "", 0, -1, 2**63 - 1, -2**63, 2**63, -2**63 - 1, 2**200, "é€\U0001f600", b"\x00" * 600]
    for i in range(1, 290):
        out.append((i * 7919, f"key-{i}", i.to_bytes(3, "little") * (i % 5 + 1))[i % 3])
    return out


def classic(seed=SEED):
    f = BloomFilter(1000, 0.01, seed=seed)
    f.update(golden_keys())
    return f


def blocked(seed=SEED):
    f = BlockedBloomFilter(1000, 2.0**-15, seed=seed)
    f.update(golden_keys())
    return f


def counting(seed=SEED):
    """Every key once, the first 60 a second time, then 30 of those taken out once."""
    f = CountingBloomFilter(1000, 0.01, seed=seed)
    keys = golden_keys()
    f.update(keys)
    f.update(keys[:60])
    for key in keys[20:50]:
        assert f.remove(key) is True
    return f


def scalable(seed=SEED):
    f = ScalableBloomFilter(50, 0.01, seed=seed)
    f.update(golden_keys())
    return f


GOLDEN = {"classic": (classic, 1344), "blocked": (blocked, 3464), "counting": (counting, 4952),
          "scalable": (scalable, 1192)}


@pytest.mark.parametrize("name", sorted(GOLDEN))
def test_snapshot_equals_the_committed_fixture(name):
    build, size = GOLDEN[name]
    want = (FIXTURES / f"{name}_golden.bin").read_bytes()
    got = build().to_bytes()
    assert len(want) == size and len(got) == size
    assert got == want


@pytest.mark.parametrize("name", sorted(GOLDEN))
def test_another_seed_does_not_equal_the_fixture(name):
    # Control: the comparison above can fail.
    build, size = GOLDEN[name]
    got = build(seed=SEED + 1).to_bytes()
    assert len(got) == size and got != (FIXTURES / f"{name}_golden.bin").read_bytes()


def test_the_key_list_has_every_kind_of_key():
    keys = golden_keys()
    assert len(keys) == 300 and {type(k) for k in keys} == {bytes, str, int}
