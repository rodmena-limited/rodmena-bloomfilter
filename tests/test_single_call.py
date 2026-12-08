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


def test_several_rounds_become_one_result_with_the_median_of_each_row(tmp_path, capsys):
    """A single round on a laptop can read 5 points off. The recorded result is the median of several."""
    paths = []
    for i, (add, blocked) in enumerate(((128.0, 80.0), (131.0, 95.0), (127.0, 84.0), (150.0, 86.0))):
        got = dict(result("1.1.0", {"add": add, "add blocked": blocked}), python="3.13.18", keys=200_000, reps=7)
        got["rows"]["add"]["cycles_min"], got["rows"]["add"]["cycles_max"] = add - 3.0, add + 9.0
        paths.append(tmp_path / f"round-{i}.json")
        paths[-1].write_text(json.dumps(got))
    out = tmp_path / "merged.json"
    assert single_call.main(["single_call.py", "--merge", *map(str, paths), "--out", str(out)]) == 0
    merged = json.loads(out.read_text())
    assert (merged["rounds"], merged["label"], merged["python"], merged["reps"]) == (4, "1.1.0", "3.13.18", 7)
    add = merged["rows"]["add"]
    assert (add["cycles"], add["cycles_min"], add["cycles_max"]) == (129.5, 124.0, 159.0)
    assert add["of_rounds"] == [128.0, 131.0, 127.0, 150.0] and add["instructions"] == 400.0
    assert merged["rows"]["add blocked"]["cycles"] == 85.0          # between 84 and 86, and 95 moves it little
    assert "4 rounds" in capsys.readouterr().out
    other = json.loads(paths[0].read_text())
    other["python"] = "3.13.7"                                      # the interpreter's share of a row differs
    paths[0].write_text(json.dumps(other))
    with pytest.raises(SystemExit, match="python"):
        single_call.main(["single_call.py", "--merge", *map(str, paths), "--out", str(out)])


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
    # The atomic OR of a concurrent filter is a locked instruction for every bit, and a default filter
    # sets seven: the tool can see a lock. Until 8 December this asked for 1.2 times the cycles of a
    # plain add, which holds for an optimised build. The coverage build is not one: a plain add cost
    # 1,012 cycles there and the seven locks 151 more.
    assert rows["add concurrent"]["cycles"] > rows["add"]["cycles"] + 60, rows


def test_single_adds_beside_a_bulk_add_are_counted_and_no_thread_is_left():
    import beside_bulk

    from rodmena_bloomfilter import BloomFilter
    got = beside_bulk.measure(BloomFilter, 2, 0.5, True)
    assert got["threads_left"] == 0
    assert got["single_adds_per_s"] > 1000 and got["bulk_passes_per_s"] >= 2.0     # the pass it was in is finished
    alone = beside_bulk.measure(BloomFilter, 1, 0.2, False)
    assert alone["bulk_passes_per_s"] == 0 and alone["single_adds_per_s"] > 1000


def test_the_calls_over_a_whole_filter_are_timed_and_two_files_are_compared(tmp_path, monkeypatch, capsys):
    import whole_filter
    monkeypatch.setattr(whole_filter, "SIZES", (("small", 20_000),))
    out = tmp_path / "now.json"
    assert whole_filter.main(["--reps", "2", "--dir", str(tmp_path / "work"), "--out", str(out)]) == 0
    got = json.loads(out.read_text())
    names = [row["row"] for row in got["rows"]]
    assert len(names) == 15 and "classic/small/clear" in names and "classic-concurrent/small/clear" not in names
    assert all(row["microseconds"] > 0 and row["payload_bytes"] > 20_000 for row in got["rows"])
    assert set(got) == {"version", "build", "python", "reps", "rows"}       # and no path of the machine it ran on
    assert not list((tmp_path / "work").iterdir())                          # the files it saved are gone
    slower = dict(got, version="slower", rows=[dict(row, microseconds=2 * row["microseconds"]) for row in got["rows"]])
    (tmp_path / "slower.json").write_text(json.dumps(slower))
    capsys.readouterr()
    assert whole_filter.compare(out, tmp_path / "slower.json") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split()[-2:] == ["slower", "ratio"] and len(lines) == 16
    assert all(line.split()[-1] == "2.00" for line in lines[1:])


def test_no_recorded_result_names_a_directory_of_the_machine_it_was_measured_on():
    """The results go into the sdist. Until 1.1.0 the gate recorded the whole path of the module it measured."""
    import gate
    base = pathlib.Path(__file__).resolve().parent.parent / "bench" / "baselines"
    files = sorted(base.glob("*.json"))
    assert len(files) >= 16 and len(list(base.glob("m12-*.json"))) == 7
    for path in files:
        assert "/home/" not in path.read_text(), path.name
    installed = "/home/someone/work/.venv/lib/python3.13/site-packages/rodmena_bloomfilter/__init__.py"
    assert gate.where(installed) == "site-packages/rodmena_bloomfilter/__init__.py"
    assert gate.where("/home/someone/work/project/src/rodmena_bloomfilter/__init__.py") == \
        "src/rodmena_bloomfilter/__init__.py"
    assert gate.where("/somewhere/else/rodmena_bloomfilter/__init__.py") == "__init__.py"
    # an installed wheel is still told from the source tree, which is what the field is for
    rivals = json.loads((base / "m12-gate-rivals-cp313-manylinux.json").read_text())
    assert rivals["environment"]["module_file"] == "site-packages/rodmena_bloomfilter/__init__.py"
