"""The extension against the pure-Python model, over more than 10,000 random cases (SPEC 17 L17;
gate 2 of the lake kernel's contract).

One case: a kind of filter, a size and a rate, a seed, a list of keys, and one way of giving them
(add, update, add_fixed, add_var). The model is given the same keys one by one. Then the results
of the calls, the whole snapshot and the answers to a list of probes must be equal. Sizes come from
the sizing generator and the snapshot from the independent decoder, so nothing the extension says
about itself is used to build what it is compared with.

The cases are drawn from one seeded generator: the same 12,000 on every run and every platform.
They are counted, by kind and way in and by special key, and the counts are asserted: a loop that
ran nothing fails. The special keys are the ones the contract names: the empty key, keys of one
byte, and the 8 bytes of NaN, -0.0, both infinities and UINT64_MAX.
"""
import collections
import functools
import pathlib
import random
import struct
import sys

import pytest

from rodmena_bloomfilter import BlockedBloomFilter, BloomFilter, CountingBloomFilter, FilterView, ScalableBloomFilter

pytest.importorskip("xxhash", reason="NOT RUN: the reference model needs the PyPI xxhash package")
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tests")]
import gen_sizing  # noqa: E402
from reference import decoder, model  # noqa: E402

CASES = 12_000
KINDS = ("classic", "blocked", "counting", "scalable-classic", "scalable-blocked")
WAYS = ("add", "update", "fixed", "fixed-int", "var")
GRIDS = {"classic": (32, 139, 213, 319, 640, 960), "blocked": (128, 213, 319, 480, 640)}
SPECIAL = {
    "empty": b"", "one byte 00": b"\x00", "one byte ff": b"\xff",
    "NaN": bytes.fromhex("000000000000f87f"), "NaN with a payload": bytes.fromhex("010000000000f07f"),
    "-0.0": struct.pack("<d", -0.0), "+0.0": bytes(8), "+inf": struct.pack("<d", float("inf")),
    "-inf": struct.pack("<d", float("-inf")), "UINT64_MAX": b"\xff" * 8, "INT64_MIN": struct.pack("<q", -2**63),
}


@functools.cache
def classic_row(grid):
    return gen_sizing.classic_row(grid)


@functools.cache
def blocked_row(grid):
    return gen_sizing.blocked_row(grid)


def classic_model(capacity, grid, seed):
    k, bpk_q16 = classic_row(grid)
    return model.ClassicModel(gen_sizing.classic_units(capacity, k, bpk_q16), k, seed)


def blocked_model(capacity, grid, seed):
    s, bpk_q16 = blocked_row(grid)
    return model.BlockedModel(gen_sizing.blocked_units(capacity, bpk_q16), s, seed)


def counting_model(capacity, grid, seed):
    k, bpk_q16 = classic_row(grid)
    counters = -(-capacity * bpk_q16 // gen_sizing.Q16) + k           # as Classic's bits (SPEC 3.4), one counter a bit
    return model.CountingModel(-(-counters // 16) * 16, k, seed)       # rounded up to a word of 16 counters


def stage_snapshot(m, capacity, grid, seed):
    common = {"grid": grid, "seed": seed, "capacity": capacity, "payload": m.payload()}
    if isinstance(m, model.BlockedModel):
        return decoder.build(kind=2, k=m.s, units=m.nblocks, **common)
    if isinstance(m, model.CountingModel):
        return decoder.build(kind=3, k=m.k, units=m.units, **common)
    return decoder.build(k=m.k, **common)


def pair(kind, capacity, grid, seed):
    """(the extension's filter, the model, a function giving the snapshot the model stands for)."""
    fpr = gen_sizing.grid_double(grid)
    if kind.startswith("scalable-"):
        stage_kind = kind.split("-")[1]
        make = classic_model if stage_kind == "classic" else blocked_model
        m = model.ScalableModel(capacity, grid, lambda stage_capacity, stage_grid: make(stage_capacity, stage_grid,
                                                                                         seed))

        def snapshot():
            stages = [(inserted, stage_snapshot(stage, capacity << i, grid + 88 + 8 * i, seed))
                      for i, (stage, inserted) in enumerate(zip(m.stages, m.inserted, strict=True))]
            return decoder.build_scalable(stage_kind=1 if stage_kind == "classic" else 2, grid=grid, seed=seed,
                                          capacity=capacity, stages=stages)
        return ScalableBloomFilter(capacity, fpr, seed=seed, kind=stage_kind), m, snapshot
    cls, make = {"classic": (BloomFilter, classic_model), "blocked": (BlockedBloomFilter, blocked_model),
                 "counting": (CountingBloomFilter, counting_model)}[kind]
    m = make(capacity, grid, seed)
    return cls(capacity, fpr, seed=seed), m, lambda: stage_snapshot(m, capacity, grid, seed)


def some_bytes(rng, width=None):
    if width is None:
        width = rng.choice((0, 1, 1, 2, 3, 7, 8, 8, 9, 16, 17, 31, 64, 129, 240, rng.randrange(300)))
    return rng.randbytes(width)


def keys_for(rng, way, count, seen):
    """`count` keys this way in can carry, special ones among them; `seen` counts those."""
    if way == "fixed-int":
        edges = (0, 1, -1, 2**63 - 1, -2**63, 2**32, -2**31)
        return [rng.choice(edges) if rng.random() < 0.2 else rng.randrange(-2**63, 2**63) for _ in range(count)]
    width = rng.choice((1, 1, 2, 4, 8, 8, 8, 16, 33)) if way == "fixed" else None
    out = []
    for _ in range(count):
        if rng.random() < 0.25:
            name = rng.choice([n for n, key in SPECIAL.items() if width is None or len(key) == width] or [None])
            if name is not None:
                seen[name] += 1
                out.append(SPECIAL[name])
                continue
        if way in ("add", "update") and rng.random() < 0.4:
            out.append(rng.choice((rng.randrange(-2**63, 2**63), rng.randrange(-2**90, 2**90), rng.randrange(50),
                                   "".join(rng.choice("aé€\U0001f600z0") for _ in range(rng.randrange(12))))))
        else:
            out.append(some_bytes(rng, width))
    return out, width


def column(values):
    ends = [0]
    for value in values:
        ends.append(ends[-1] + len(value))
    width = 8 if len(ends) % 2 else 4
    return struct.pack(f"<{len(ends)}{'Q' if width == 8 else 'I'}", *ends), b"".join(values), width


def give(f, way, keys, width):
    """Give the keys to the extension's filter this way; what the calls returned, as a list of new keys counted."""
    if way == "add":
        return [f.add(key) for key in keys]
    if way == "update":
        return f.update(iter(keys))
    if way == "fixed":
        return f.add_fixed(b"".join(keys), width)
    if way == "fixed-int":
        return f.add_fixed(struct.pack(f"<{len(keys)}q", *keys), 8, domain="int")
    offsets, data, offset_width = column(keys)
    return f.add_var(offsets, data, offset_width=offset_width)


def ask(f, way, probes, width):
    """The answers to the probes, asked the way the keys were given, as a list of bools."""
    if way == "add":
        return [probe in f for probe in probes]
    if way == "update":
        return list(f.contains_many(probes))
    if way == "fixed":
        return [bool(flag) for flag in f.contains_fixed(b"".join(probes), width)]
    if way == "fixed-int":
        return [bool(flag) for flag in f.contains_fixed(struct.pack(f"<{len(probes)}q", *probes), 8, domain="int")]
    offsets, data, offset_width = column(probes)
    return [bool(flag) for flag in f.contains_var(offsets, data, offset_width=offset_width)]


def run(cases, seed=20261208):
    """Run `cases` cases. Returns (cases by (kind, way), special keys given, keys given, probes asked)."""
    rng = random.Random(seed)
    cells, seen, given, asked = collections.Counter(), collections.Counter(), 0, 0
    for case in range(cases):
        kind, way = rng.choice(KINDS), rng.choice(WAYS)
        grid = rng.choice(GRIDS["blocked" if "blocked" in kind else "classic"])
        capacity = rng.choice((1, 2, 7, 30, rng.randrange(1, 200)))
        filter_seed = rng.choice((0, rng.getrandbits(64)))
        what = f"case {case}: {kind}, {way}, capacity {capacity}, grid {grid}, seed {filter_seed}"
        f, m, snapshot = pair(kind, capacity, grid, filter_seed)
        assert f.to_bytes() == snapshot(), what                       # empty
        for _ in range(rng.choice((1, 1, 2))):                         # a second batch lands on a filter in use
            got = keys_for(rng, way, rng.choice((0, 1, 2, 5, rng.randrange(60))), seen)
            keys, width = (got, 8) if way == "fixed-int" else got
            if not keys and way == "fixed":
                width = 1
            expected = [m.add(key) for key in keys]
            returned = give(f, way, keys, width)
            assert returned == (expected if way == "add" else sum(expected)), what
            given += len(keys)
            if kind == "counting" and keys and rng.random() < 0.5:
                for key in rng.sample(keys, len(keys) // 2):
                    assert f.remove(key) is m.remove(key), what
            assert f.to_bytes() == snapshot(), what
            fresh = keys_for(rng, way, rng.randrange(1, 20), collections.Counter())
            probes = keys + (fresh if way == "fixed-int" else [p for p in fresh[0] if width is None or len(p) == width])
            if way == "fixed":
                probes = [p for p in probes if len(p) == width]
            answers = [probe in m for probe in probes]
            assert ask(f, way, probes, width) == answers, what
            if kind != "counting":
                assert all(answers[:len(keys)]), what                 # nothing given is ever reported absent
            if case % 16 == 0:
                assert ask(FilterView(f.to_bytes()), way if way != "add" else "update", probes, width) == answers, what
            asked += len(probes)
        cells[kind, way] += 1
    return cells, seen, given, asked


def test_twelve_thousand_random_cases_agree_with_the_model_and_are_counted():
    cells, seen, given, asked = run(CASES)
    assert sum(cells.values()) == CASES >= 10_000
    assert set(cells) == {(kind, way) for kind in KINDS for way in WAYS} and min(cells.values()) >= 400, cells
    assert set(seen) == set(SPECIAL) and min(seen.values()) >= 1000, seen
    assert given >= 100_000 and asked >= 200_000, (given, asked)


def test_the_comparison_fails_when_the_two_sides_differ(monkeypatch):
    """The model made to hash another seed: the first case with a key in it must stop the run."""
    real = model.hash_pair
    monkeypatch.setattr(model, "hash_pair", lambda key, seed=0: real(key, seed ^ 1))
    with pytest.raises(AssertionError, match=r"^case \d+: "):
        run(50)
    monkeypatch.setattr(model, "hash_pair", real)
    cells, _, given, _ = run(50)                                       # and the same 50 cases pass unbroken
    assert sum(cells.values()) == 50 and given > 300
