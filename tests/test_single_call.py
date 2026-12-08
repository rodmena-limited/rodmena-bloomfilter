"""bench/single_call.py: the cycles of one add and one lookup (SPEC 17 L20, L22)."""
import json
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "bench"))
import perfcount
import single_call


def result(label, cycles):
    rows = {name: {"cycles": c, "cycles_min": c, "cycles_max": c, "instructions": 400.0, "clean": 1.0}
            for name, c in cycles.items()}
    return {"version": "0", "label": label, "rows": rows}


def test_two_results_are_compared_row_by_row_and_the_largest_rise_is_named(tmp_path, capsys):
    old, new = tmp_path / "old.json", tmp_path / "new.json"
    old.write_text(json.dumps(result("1.0.0", {"add": 128.0, "add blocked": 80.0, "hit": 150.0})))
    new.write_text(json.dumps(result("locked", {"add": 162.0, "add blocked": 118.0, "hit": 150.0})))
    worst = single_call.compare(old, new)
    assert worst == pytest.approx(47.5)                    # 80 -> 118, the Blocked filter's add
    lines = capsys.readouterr().out.splitlines()
    assert "1.0.0" in lines[0] and "locked" in lines[0]
    assert lines[1].split()[:3] == ["add", "128.0", "162.0"] and "+26.6 %" in lines[1]
    assert "+0.0 %" in lines[3]
    assert lines[-1] == "largest rise in cycles: +47.5 %"
    assert single_call.compare(new, old) == pytest.approx(0.0)     # nothing rose the other way round


def test_every_class_has_a_row_and_a_lock_free_filter_costs_more_cycles_than_a_plain_one(tmp_path):
    try:
        with perfcount.Counters():
            pass
    except perfcount.Unavailable as e:              # a container without the counters, as on the house CI
        pytest.skip(f"NOT RUN: {e}")
    out = tmp_path / "now.json"
    assert single_call.main(["single_call.py", "--reps", "1", "--label", "here", "--out", str(out)]) == 0
    got = json.loads(out.read_text())
    rows = got["rows"]
    assert set(rows) == {"add", "add blocked", "add counting", "add scalable", "add concurrent", "hit"}
    assert got["label"] == "here" and got["keys"] == 200_000
    for name, row in rows.items():
        assert 20 < row["cycles"] < 5000 and 50 < row["instructions"] < 5000, (name, row)
        assert row["clean"] > 0.5, (name, row)
    # the atomic OR of a concurrent filter is a locked instruction for every bit: the tool can see a lock
    assert rows["add concurrent"]["cycles"] > rows["add"]["cycles"] * 1.2, rows


def test_single_adds_beside_a_bulk_add_are_counted_and_no_thread_is_left():
    import beside_bulk

    from rodmena_bloomfilter import BloomFilter
    got = beside_bulk.measure(BloomFilter, 2, 0.5, True)
    assert got["threads_left"] == 0
    assert got["single_adds_per_s"] > 1000 and got["bulk_passes_per_s"] >= 2.0     # the pass it was in is finished
    alone = beside_bulk.measure(BloomFilter, 1, 0.2, False)
    assert alone["bulk_passes_per_s"] == 0 and alone["single_adds_per_s"] > 1000
