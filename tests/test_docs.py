"""The documentation in docs/ is true to the library (SPEC D2-D5): its examples run, its reference
names every public member, its figures are the library's and the benchmark files', and the tool
that publishes it does what it says.
"""
import doctest
import json
import os
import pathlib
import pickle
import re
import struct
import subprocess
import sys

import pytest

import rodmena_bloomfilter
from rodmena_bloomfilter import (
    BlockedBloomFilter,
    BloomFilter,
    CountingBloomFilter,
    FilterView,
    ScalableBloomFilter,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
pytestmark = pytest.mark.skipif(not DOCS.is_dir(), reason="NOT RUN: docs/ is not part of this copy of the project")
sys.path.insert(0, str(ROOT / "tools"))

PAGES = {path.stem: path.read_text() for path in sorted(DOCS.glob("*.md"))} if DOCS.is_dir() else {}
BLOCKS = [(name, kind, number, code)
          for name, text in PAGES.items()
          for number, (kind, code) in enumerate(re.findall(r"```(\w+)\n(.*?)```", text, flags=re.DOTALL))]
SCRIPTS = [block for block in BLOCKS if block[1] == "python"]
SESSIONS = [block for block in BLOCKS if block[1] == "pycon"]


def ids(blocks):
    return [f"{name}-{number}" for name, _, number, _ in blocks]


def test_the_pages_and_their_examples_are_all_there():
    import publish_docs
    assert sorted(PAGES) == sorted(publish_docs.PAGES) and len(PAGES) == 19
    assert publish_docs.PAGES[:2] == ["index", "getting-started"]   # a reader meets these two first
    assert {kind for _, kind, _, _ in BLOCKS} == {"python", "pycon", "sh", "text"}   # no language without a test
    assert len(SCRIPTS) >= 45 and len(SESSIONS) >= 4
    assert all("assert " in code for _, _, _, code in SCRIPTS)      # a script that checks nothing shows nothing
    assert all(">>> " in code for _, _, _, code in SESSIONS)


@pytest.mark.parametrize("block", SCRIPTS, ids=ids(SCRIPTS))
def test_a_python_example_runs_as_a_program_of_its_own(block, tmp_path):
    name, _, number, code = block
    script = tmp_path / f"{name}_{number}.py"
    script.write_text(code)
    # The library this test imported is the one the example gets, wherever the example is run from.
    here = str(pathlib.Path(rodmena_bloomfilter.__file__).resolve().parent.parent)
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [here, os.environ.get("PYTHONPATH")])))
    done = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=300, cwd=tmp_path,
                          env=env, check=False)
    assert done.returncode == 0, f"{name}.md, block {number}:\n{done.stderr[-1500:]}"


@pytest.mark.parametrize("block", SESSIONS, ids=ids(SESSIONS))
def test_an_interactive_example_prints_what_the_page_shows(block):
    name, _, number, code = block
    test = doctest.DocTestParser().get_doctest(code, {}, f"{name}.md block {number}", None, 0)
    assert len(test.examples) >= 2
    runner = doctest.DocTestRunner(optionflags=doctest.ELLIPSIS)
    shown = []
    runner.run(test, out=shown.append)
    assert runner.failures == 0, "".join(shown)
    assert runner.tries == len(test.examples)


def test_every_link_between_pages_leads_to_a_page():
    for name, text in PAGES.items():
        targets = re.findall(r"\]\(([a-z0-9-]+)\.md(?:#[\w-]+)?\)", text)
        assert all(target in PAGES for target in targets), (name, [t for t in targets if t not in PAGES])
    linked_from_home = set(re.findall(r"\]\(([a-z0-9-]+)\.md\)", PAGES["index"]))
    assert linked_from_home == set(PAGES) - {"index"}                # the home page leads everywhere


def public(cls):
    return {name for name in dir(cls) if not name.startswith("_")}


def section(page, heading):
    """The text under one `## heading` of a page."""
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", page, flags=re.DOTALL | re.MULTILINE)
    assert match is not None, f"no section {heading!r}"
    return match.group(1)


def test_the_reference_names_every_public_member():
    page = PAGES["api-reference"]
    for cls in (BloomFilter, ScalableBloomFilter, FilterView):
        text = section(page, cls.__name__)
        missing = sorted(name for name in public(cls) if not re.search(rf"\b{name}\b", text))
        assert missing == [], (cls.__name__, missing)
    # The other two are described by their difference from BloomFilter: the page has to be right about it.
    assert public(BlockedBloomFilter) == public(BloomFilter)
    assert public(CountingBloomFilter) == public(BloomFilter) | {"remove"}
    assert re.search(r"\bremove\b", section(page, "CountingBloomFilter"))
    # "without | and &" - asked of an object: every class has an __or__ of its own, for `A | B` in annotations
    assert not hasattr(CountingBloomFilter(10), "__or__") and hasattr(BloomFilter(10), "__or__")
    assert CountingBloomFilter(10).concurrent is False                                         # "always False"
    for gone in ("num_hashes", "concurrent", "readonly", "flush", "create", "open", "__or__"):  # "has no ..."
        assert not hasattr(ScalableBloomFilter(10), gone), gone
    exceptions = section(page, "Exceptions")
    for name in ("CorruptFilterError", "ReadOnlyError", "LockedError", "BufferContractError", "FilterStateError"):
        assert name in exceptions and name in rodmena_bloomfilter.__all__
    assert set(rodmena_bloomfilter.__all__) - {"__version__"} == {
        "BloomFilter", "BlockedBloomFilter", "CountingBloomFilter", "ScalableBloomFilter",
        "CorruptFilterError", "ReadOnlyError", "LockedError", "BufferContractError", "FilterStateError",
        "WIRE_VERSION", "FilterView"}
    assert all(f"## {name}" in page for name in ("BloomFilter", "BlockedBloomFilter", "CountingBloomFilter",
                                                 "ScalableBloomFilter", "FilterView"))
    # what the page says a view does not have: nothing that changes a filter, saves one or makes another
    assert public(FilterView) & (public(BloomFilter) - {"contains_many", "contains_fixed", "count_fixed",
                                                        "contains_var", "count_var", "close", "closed", "capacity",
                                                        "fpr", "seed", "num_bits", "size_in_bytes"}) == set()
    assert public(FilterView) - public(ScalableBloomFilter) == set()   # and nothing a filter does not have


def message_of(call):
    """The text of the exception `call` raises, as `Type: message`."""
    try:
        call()
    except Exception as error:
        return f"{type(error).__name__}: {error}"
    raise AssertionError("nothing was raised")


def test_the_error_messages_on_the_troubleshooting_page_are_the_ones_the_library_gives(tmp_path):
    page = PAGES["troubleshooting-and-faq"]
    live, snap = str(tmp_path / "f.rbf"), str(tmp_path / "f.snap")
    writer = BloomFilter.create(live, 100)
    BloomFilter(100).save(snap)
    reader = BloomFilter.open(live, readonly=True)
    closed = BloomFilter(10)
    closed.close()
    data = BloomFilter(10).to_bytes()
    raised = [
        lambda: BloomFilter(0), lambda: BloomFilter(1.0), lambda: BloomFilter(10, 0.9),
        lambda: BlockedBloomFilter(10, 0.1), lambda: BloomFilter(10, 1), lambda: BloomFilter(10, seed=-1),
        lambda: BloomFilter(10, concurrent=1), lambda: ScalableBloomFilter(10, kind="x"),
        lambda: BloomFilter(10).add(1.5), lambda: BloomFilter(10).add(memoryview(b"abcdef")[::2]),
        lambda: BloomFilter(10).update("abc"), lambda: BloomFilter(10).add_fixed(bytes(4000), 3),
        lambda: BloomFilter(10).add_fixed(bytes(8), 4, domain="int"), lambda: closed.add(1),
        lambda: BloomFilter(10).add_var(struct.pack("<3I", 0, 5, 2), b"abcde"),
        lambda: BloomFilter(10).add_var(struct.pack("<2I", 0, 9), b"abcde"),
        lambda: BloomFilter(10).add_var(bytes(7), b"abcde"),
        lambda: reader.add(1), lambda: BloomFilter(10, concurrent=True).clear(),
        lambda: BloomFilter.from_bytes(data[:-1]), lambda: BloomFilter.from_bytes(b"hello"),
        lambda: BloomFilter.load(live), lambda: BloomFilter.open(snap), lambda: BlockedBloomFilter.load(snap),
    ]
    for call in raised:
        text = message_of(call)
        assert f"`{text}" in page, text                              # the row begins with exactly this text
    differ = "ValueError: RBF_E_MISMATCH: the filters differ in size, number of hashes or seed"   # its first half
    assert message_of(lambda: BloomFilter(100) | BloomFilter(200)).startswith(differ) and f"`{differ}`" in page
    assert message_of(lambda: BloomFilter.open(live)).startswith("LockedError: [Errno 11] another writer has the")
    assert "`LockedError: another writer has the filter open`" in page
    pickled = "TypeError: RBF_E_TYPE: a file-backed filter cannot be pickled"
    assert message_of(lambda: pickle.dumps(writer)).startswith(pickled) and f"`{pickled}`" in page
    forked = ("FilterStateError: RBF_E_FORKED: a file-backed filter cannot be used in a forked child; "
              "open the file again")
    assert f"`{forked}`" in page                           # raised in a child process: tests/test_status.py
    writer.close()


def rows(page, first_cell):
    """The cells of the table row of a page that begins with `first_cell`."""
    found = [line for line in page.splitlines() if line.startswith(f"| {first_cell} |")]
    assert len(found) == 1, (first_cell, found)
    return [cell.strip() for cell in found[0].strip("|").split("|")]


def test_the_memory_figures_are_the_librarys():
    million = 10**6
    sizes = {"`BloomFilter`": BloomFilter(million, 0.01), "`BlockedBloomFilter`": BlockedBloomFilter(million, 0.01),
             "`CountingBloomFilter`": CountingBloomFilter(million, 0.01)}
    for name, made in sizes.items():                                 # the table on the home page, in MiB
        assert rows(PAGES["index"], name)[2] == f"{made.size_in_bytes / 2**20:.2f} MiB"
    table = PAGES["choosing-a-filter"]
    for asked, shown in ((0.05, "0.05"), (0.01, "0.01"), (0.001, "0.001"), (1e-4, "0.0001"), (1e-6, "0.000001"),
                         (1e-9, "0.000000001")):
        classic, blocked = BloomFilter(million, asked), BlockedBloomFilter(million, asked)
        assert rows(table, shown)[1:] == [f"{classic.num_bits / million:.1f}", f"{blocked.num_bits / million:.1f}",
                                          f"{100 * (blocked.num_bits / classic.num_bits - 1):.1f} % more"]
    assert rows(table, "`CountingBloomFilter`")[2] == f"{CountingBloomFilter(million, 0.01).num_bits * 4 / million:.1f}"
    assert BloomFilter(million, 0.01).num_hashes == 7                # "7 of them at a rate of 1 %"
    assert {BlockedBloomFilter(10, p).num_hashes for p in (2.0**-4, 1e-3, 1e-4, 1e-9)} == {8, 16, 24}
    # "up to 2.1 % stricter than you asked"
    assert all(0.979 * asked <= BloomFilter(10, asked).fpr <= asked for asked in (0.5, 0.3, 0.01, 1e-6))
    # "The first stage aims at about 15 % of your rate and each later stage at 84 % of the one before"
    assert round(2 ** (-88 / 32), 2) == 0.15 and round(2 ** (-8 / 32), 2) == 0.84


def test_the_performance_figures_are_the_recorded_ones():
    page, base = PAGES["performance"], ROOT / "bench" / "baselines"
    rivals = json.loads((base / "m11-gate-rivals-cp313-manylinux.json").read_text())
    assert rivals["summary"] == {"WIN": 48, "INCONCLUSIVE": 0, "LOSS": 0} and len(rivals["not_run"]) == 12
    assert "Of 60 planned rows, 48 could be measured. All 48 were wins" in page
    by_rival = {}
    for row in rivals["rows"]:
        by_rival.setdefault(row["rival"], []).append(row["ratio"])
    for rival, ratios in by_rival.items():
        digits = 1 if min(ratios) >= 30 else 2
        assert rows(page, rival)[1:] == [str(len(ratios)), f"{min(ratios):.{digits}f} to {max(ratios):.{digits}f}"]
    closest = min(rivals["rows"], key=lambda row: row["ratio_low"])
    assert (closest["rival"], closest["kind"], closest["op"]) == ("fastbloom-rs", "int", "update")
    low, high = closest["ratio_low"], closest["ratio_high"]
    assert f"at {closest['ratio']:.2f} with an interval of\n{low:.2f} to {high:.2f}" in page
    ours = {}
    for row in rivals["rows"]:
        if row["kind"] == "bytes":
            ours.setdefault(row["op"], []).append(row["ours_cycles_per_key"])
    assert all(175 <= c <= 195 for c in ours["add"]) and all(205 <= c <= 222 for c in ours["hit"])
    assert all(175 <= c <= 185 for c in ours["miss"]) and all(112 <= c <= 118 for c in ours["update"])
    saved = 1 - sum(ours["update"]) / len(ours["update"]) / (sum(ours["add"]) / len(ours["add"]))
    assert 0.33 < saved < 0.39
    assert "about 35 % less per key" in page and "about 35 % less per key" in PAGES["keys-and-batch-calls"]
    counts = {row["row"]: row["instructions_per_key"] for row in
              json.loads((base / "m11-instructions-cp313-manylinux.json").read_text())["rows"]}
    for cell, row in (("`add(key)`, `bytes` keys", "classic/bytes/add"),
                      ("`update(keys)`, `bytes` keys", "classic/bytes/update"),
                      ("`BloomFilter.add_fixed`", "classic/fixed/add"),
                      ("`BlockedBloomFilter.add_fixed`", "blocked/fixed/add"),
                      ("`CountingBloomFilter.add_fixed`", "counting/fixed/add"),
                      ("`ScalableBloomFilter.add_fixed`", "scalable/fixed/add")):
        assert rows(page, cell)[1] == f"{counts[row]:.0f}"
    large = json.loads((base / "m11-gate-large-cp313-manylinux.json").read_text())["rows"][0]
    assert f"cost {large['blocked_cycles_per_key']:.0f} cycles per\nkey in a `BlockedBloomFilter` and " \
           f"{large['classic_cycles_per_key']:.0f} in a `BloomFilter`" in page
    assert f"The ratio is {large['ratio']:.2f}, with an interval of\n{large['ratio_low']:.2f} to " \
           f"{large['ratio_high']:.2f}." in page


SINGLE_CALLS = (("`add(key)`", "add"), ("`add(key)`, `BlockedBloomFilter`", "add blocked"),
                ("`add(key)`, `CountingBloomFilter`", "add counting"),
                ("`add(key)`, `ScalableBloomFilter`", "add scalable"),
                ("`add(key)`, `concurrent=True`", "add concurrent"), ("`key in f`, key present", "hit"))
BUFFER_CALLS = (("`add_fixed`, `BloomFilter`", "classic/fixed/add"),
                ("`add_fixed`, `BlockedBloomFilter`", "blocked/fixed/add"),
                ("`add_fixed`, `CountingBloomFilter`", "counting/fixed/add"),
                ("`add_fixed`, `ScalableBloomFilter`", "scalable/fixed/add"),
                ("`add_fixed`, `concurrent=True`", "concurrent/fixed/add"),
                ("`add(key)` of a `bytes` key", "classic/bytes/add"),
                ("`update(keys)` of `bytes` keys", "classic/bytes/update"))


def test_the_figures_for_1_1_0_are_the_recorded_ones():
    """SPEC 17 L20: 1.1.0 against 1.0.0, both measured in one session on 8 December (bench/baselines/m12-*)."""
    part = section(PAGES["performance"], "Release 1.1.0 against 1.0.0")
    flat, base = " ".join(part.split()), ROOT / "bench" / "baselines"

    def load(name, prefix="m12"):
        return json.loads((base / f"{prefix}-{name}-cp313-manylinux.json").read_text())

    rivals = load("gate-rivals")
    assert rivals["summary"] == {"WIN": 48, "INCONCLUSIVE": 0, "LOSS": 0} and len(rivals["not_run"]) == 12
    assert "48 rows could be measured and all 48 were wins" in flat
    closest = min(rivals["rows"], key=lambda row: row["ratio_low"])
    assert (closest["rival"], closest["kind"], closest["op"]) == ("rbloom", "int", "miss")
    assert (f"at {closest['ratio']:.2f} with an interval of {closest['ratio_low']:.2f} to "
            f"{closest['ratio_high']:.2f}") in flat
    old, new = load("single-call-1.0.0"), load("single-call")
    assert (old["version"], new["version"], old["python"]) == ("1.0.0", "1.1.0", new["python"])
    for cell, row in SINGLE_CALLS:
        before, after = old["rows"][row], new["rows"][row]
        change = 100 * (after["cycles"] / before["cycles"] - 1)
        assert rows(part, cell)[1:] == [f"{before['cycles']:.0f}", f"{after['cycles']:.0f}", f"{change:+.1f} %",
                                        f"{before['instructions']:.0f} / {after['instructions']:.0f}"]
        assert change <= 10.0, (row, change)          # L20 asks it of the adds; the lookup keeps to it too
    before = {row["row"]: row["instructions_per_key"] for row in load("instructions", "m11")["rows"]}
    after = {row["row"]: row["instructions_per_key"] for row in load("instructions")["rows"]}
    for cell, row in BUFFER_CALLS:
        assert rows(part, cell)[1:] == [f"{before[row]:.0f}", f"{after[row]:.0f}",
                                        f"{100 * (after[row] / before[row] - 1):+.1f} %"]
    was = {row["row"]: row["microseconds"] for row in load("whole-1.0.0")["rows"]}
    ratio = {row["row"]: row["microseconds"] / was[row["row"]] for row in load("whole")["rows"]}
    clear = [value for name, value in ratio.items() if name.endswith("/clear")]
    assert len(clear) == 6 and f"`clear()` takes {min(clear):.1f} to {max(clear):.1f} times as long" in flat
    odd = "classic-concurrent/1MiB/to_bytes"
    assert f"took {ratio[odd]:.2f} times as long" in flat
    rest = [value for name, value in ratio.items() if not name.endswith("/clear") and name != odd]
    assert len(rest) == 23 and f"between {min(rest):.2f} and {max(rest):.2f} times" in flat


def test_the_publisher_splits_a_page_and_rewrites_its_links():
    import publish_docs
    assert publish_docs.split_page("# A title\n\nBody text.\n") == ("A title", "Body text.\n")
    with pytest.raises(SystemExit):
        publish_docs.split_page("No title here\n")
    base, names = "https://kb.example/docs/w/s", {"index", "other-page"}
    body = "See [this](other-page.md), [that](other-page.md#part), [home](index.md) and [out](https://x.example/a.md)."
    assert publish_docs.rewrite_links(body, base, names) == (
        f"See [this]({base}/other-page), [that]({base}/other-page#part), [home]({base}) and "
        "[out](https://x.example/a.md).")
    with pytest.raises(SystemExit, match=r"missing\.md, which is not a page"):
        publish_docs.rewrite_links("[x](missing.md)", base, names)


def test_the_publishers_plan_deals_the_pages_to_the_documents_in_the_order_of_their_ids():
    import publish_docs
    pages = [{"slug": "index", "title": "Home", "body": "a"}, {"slug": "two", "title": "Two", "body": "b"}]
    assert publish_docs.plan(pages, [], None) == [("create", "2 more document(s)")]

    def doc(doc_id, slug, title, body, status="public", position=0):
        return {"id": doc_id, "slug": slug, "title": title, "body": body, "status": status, "position": position}

    done = [doc("2", "two", "Two", "b", position=1), doc("1", "index", "Home", "a")]      # listed in any order
    assert publish_docs.plan(pages, done, "1") == []                 # a second run changes nothing
    # The public list is sorted by id: with the pages the other way round, each has to change house.
    crossed = [doc("1", "two", "Two", "b", position=1), doc("2", "index", "Home", "a")]
    assert publish_docs.plan(pages, crossed, "2") == [
        ("address", "index"), ("save", "index"), ("publish", "index"), ("move", "index"),
        ("address", "two"), ("save", "two"), ("publish", "two"), ("move", "two"), ("home", "index")]
    edited = [doc("1", "index", "Home", "a"), doc("2", "two", "Two", "old text", position=1)]
    assert publish_docs.plan(pages, edited, "1") == [("save", "two"), ("publish", "two")]
    draft = [doc("1", "index", "Home", "a", status="draft"), doc("2", "two", "Two", "b", position=1)]
    assert publish_docs.plan(pages, draft, "1") == [("publish", "index")]
    fresh = [doc("1", "new-page-0", "(being published)", "", status="draft"), doc("2", "two", "Two", "b", position=1)]
    assert publish_docs.plan(pages, fresh, None) == [
        ("address", "index"), ("save", "index"), ("publish", "index"), ("home", "index")]


def test_the_publisher_never_puts_the_key_in_what_it_prints(capsys, monkeypatch):
    import publish_docs
    secret = "kb_svc_not-a-real-key"
    for name, value in (("KB_BASE_URL", "https://kb.example"), ("KB_WORKSPACE", "w"), ("KB_SPACE", "s"),
                        ("KB_API_KEY", secret)):
        monkeypatch.setenv(name, value)
    env = publish_docs.environment()
    pages = publish_docs.local_pages(env)
    assert len(pages) == 19 and pages[0]["slug"] == "index" and pages[0]["title"] == "01 - Introduction"
    assert [page["title"][:5] for page in pages] == [f"{n:02d} - " for n in range(1, 20)]   # numbered in sequence
    assert pages[1]["title"] == "02 - Getting started" and pages[-1]["title"] == "19 - Glossary"
    assert all(".md)" not in page["body"] or "https://" in page["body"] for page in pages)
    assert "https://kb.example/docs/w/s/choosing-a-filter" in pages[0]["body"]
    print(publish_docs.public_base(env), publish_docs.phrase_of(pages[0]["body"]))
    assert secret not in capsys.readouterr().out
    monkeypatch.delenv("KB_API_KEY")
    with pytest.raises(SystemExit, match="not set: KB_API_KEY"):
        publish_docs.environment()
