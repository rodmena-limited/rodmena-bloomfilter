"""The benchmark scenario table and the rival adapters (SPEC 7)."""
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "bench"))
import rivals
import scenarios


def test_scenario_table_is_the_frozen_one():
    assert (scenarios.CAPACITY, scenarios.FPR, scenarios.CHUNK, scenarios.REPETITIONS) == (100_000, 0.01, 2_000, 15)
    assert scenarios.KEY_KINDS == ("bytes", "str", "int")
    assert scenarios.OPERATIONS == ("add", "hit", "miss", "update")
    assert scenarios.RIVALS == ("rbloom", "fastbloom-rs", "simplebloom", "pybloomfiltermmap3", "pybloom-live")
    assert set(rivals.ADAPTERS) == set(scenarios.RIVALS)


def test_bytes_and_str_keys_are_16_long_and_spell_the_same_number():
    assert scenarios.make_keys("bytes", 7, 2) == [b"0000000000000007", b"0000000000000008"]
    assert scenarios.make_keys("str", 7, 2) == ["0000000000000007", "0000000000000008"]


def test_int_keys_are_distinct_large_and_non_negative():
    keys = scenarios.make_keys("int", 0, 50_000)
    assert keys[0] == 0x9E3779B97F4A7C15 & (2**63 - 1) == 0x1E3779B97F4A7C15
    assert len(set(keys)) == 50_000
    assert all(0 <= k < 2**63 for k in keys)
    assert sum(k >= 2**40 for k in keys) > 49_900          # not the small cached integers


@pytest.mark.parametrize("kind", scenarios.KEY_KINDS)
def test_keys_are_fresh_objects_and_disjoint_ranges_do_not_overlap(kind):
    a, again, b = (scenarios.make_keys(kind, s, 1000) for s in (0, 0, 1000))
    assert a == again and all(x is not y for x, y in zip(a, again))
    assert set(a).isdisjoint(b)


def test_unknown_key_kind_is_rejected():
    with pytest.raises(ValueError, match="unknown key kind 'float'"):
        scenarios.make_keys("float", 0, 1)


def test_loop_helpers_visit_every_key_and_count_hits():
    seen = []
    rivals.loop_call(seen.append, [1, 2, 3])
    assert seen == [1, 2, 3]
    assert rivals.loop_test(lambda k: k % 2, [1, 2, 3, 5]) == 3
    assert rivals.loop_in({1, 5}, [1, 2, 3, 5]) == 2
    grown = []
    rivals.loop_iadd(grown, [[1], [2]])
    assert grown == [1, 2]


@pytest.mark.parametrize("name", scenarios.RIVALS)
def test_rival_adapter_adds_finds_and_rarely_reports_absent_keys(name):
    adapter = rivals.ADAPTERS[name]
    if not adapter.available():
        pytest.skip(f"NOT RUN: {name} is not installed in this environment")
    for kind in adapter.kinds:
        f = adapter.make(5000, 0.01)
        adapter.adder(f, kind)(scenarios.make_keys(kind, 0, 5000))
        assert adapter.tester(f, kind)(scenarios.make_keys(kind, 0, 5000)) == 5000
        assert adapter.tester(f, kind)(scenarios.make_keys(kind, 5000, 5000)) < 150       # 1 % of 5000 = 50
        assert 8.0 < adapter.bits(f) / 5000 < 12.0
        bulk = adapter.make(5000, 0.01)
        if adapter.updater(bulk, kind) is not None:
            adapter.updater(bulk, kind)(scenarios.make_keys(kind, 0, 5000))
            assert adapter.tester(bulk, kind)(scenarios.make_keys(kind, 0, 5000)) == 5000
    assert adapter.kinds == (("str",) if name == "simplebloom" else ("bytes", "str", "int"))


def test_our_adapter_adds_finds_and_rarely_reports_absent_keys():
    adapter = rivals.OURS
    assert adapter.available() is True
    assert adapter.name not in rivals.ADAPTERS                # reported beside the rivals, not as one of them
    for kind in ("bytes", "str", "int"):
        f = adapter.make(5000, 0.01)
        adapter.adder(f, kind)(scenarios.make_keys(kind, 0, 5000))
        assert adapter.tester(f, kind)(scenarios.make_keys(kind, 0, 5000)) == 5000
        assert adapter.tester(f, kind)(scenarios.make_keys(kind, 5000, 5000)) < 150
        assert adapter.bits(f) == 48064                       # ceil(5000 * 9.6103) + 7 = 48059, up to 64s
        bulk = adapter.make(5000, 0.01)
        counted = adapter.updater(bulk, kind)(scenarios.make_keys(kind, 0, 5000))
        assert 4950 <= counted <= 5000                        # a few keys already look present when added
        assert bulk.to_bytes() == f.to_bytes()
    assert adapter.kinds == ("bytes", "str", "int")
