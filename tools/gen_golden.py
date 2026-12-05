#!/usr/bin/env python3
"""Generate tests/fixtures/classic_golden.bin, blocked_golden.bin, counting_golden.bin and
scalable_golden.bin: the snapshots every build must produce (C9).

Nothing here comes from the library. The bits come from the pure-Python
reference model, the layout from the independent decoder, the checksums from
the PyPI xxhash package, and the size from the sizing fixture.

usage: gen_golden.py [--check]
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from reference import decoder, model  # noqa: E402

OUT = ROOT / "tests" / "fixtures" / "classic_golden.bin"
# BloomFilter(1000, 0.01, seed=SEED): grid 213, 7 probes, 9664 bits (tests/fixtures/sizing_golden.json).
CAPACITY, GRID, K, UNITS, SEED = 1000, 213, 7, 9664, 0x1122334455667788
BLOCKED_OUT = ROOT / "tests" / "fixtures" / "blocked_golden.bin"
# BlockedBloomFilter(1000, 2**-15, seed=SEED): grid 480, 2 bits per sector, 52 blocks (same fixture).
BLOCKED_CAPACITY, BLOCKED_GRID, BLOCKED_S, BLOCKED_BLOCKS = 1000, 480, 2, 52
COUNTING_OUT = ROOT / "tests" / "fixtures" / "counting_golden.bin"
# CountingBloomFilter(1000, 0.01, seed=SEED): grid 213, 7 probes, 9632 counters (9618 rounded up to 16).
COUNTING_UNITS = 9632
SCALABLE_OUT = ROOT / "tests" / "fixtures" / "scalable_golden.bin"
SCALABLE_INITIAL = 50


def keys():
    """300 keys of every supported kind."""
    out = [b"", "", 0, -1, 2**63 - 1, -2**63, 2**63, -2**63 - 1, 2**200, "é€\U0001f600", b"\x00" * 600]
    for i in range(1, 290):
        out.append((i * 7919, f"key-{i}", i.to_bytes(3, "little") * (i % 5 + 1))[i % 3])
    return out


def render():
    m = model.ClassicModel(UNITS, K, SEED)
    for key in keys():
        m.add(key)
    return decoder.build(k=K, grid=GRID, seed=SEED, capacity=CAPACITY, payload=m.payload())


def render_blocked():
    m = model.BlockedModel(BLOCKED_BLOCKS, BLOCKED_S, SEED)
    for key in keys():
        m.add(key)
    return decoder.build(kind=2, k=BLOCKED_S, grid=BLOCKED_GRID, seed=SEED, capacity=BLOCKED_CAPACITY,
                         payload=m.payload(), units=BLOCKED_BLOCKS)


def render_counting():
    """Every key once, the first 60 a second time, then 30 of those taken out once."""
    m = model.CountingModel(COUNTING_UNITS, K, SEED)
    for key in keys() + keys()[:60]:
        m.add(key)
    for key in keys()[20:50]:
        assert m.remove(key) is True
    return decoder.build(kind=3, k=K, grid=GRID, seed=SEED, capacity=CAPACITY, payload=m.payload(),
                         units=COUNTING_UNITS)


def render_scalable():
    """ScalableBloomFilter(50, 0.01, seed=SEED) given every key: three Classic stages, sized by the generator."""
    import gen_sizing

    def stage(capacity, grid):
        k, bpk_q16 = gen_sizing.classic_row(grid)
        return model.ClassicModel(gen_sizing.classic_units(capacity, k, bpk_q16), k, SEED)
    m = model.ScalableModel(SCALABLE_INITIAL, GRID, stage)
    for key in keys():
        m.add(key)
    stages = [(inserted, decoder.build(k=s.k, grid=GRID + 88 + 8 * i, seed=SEED, capacity=SCALABLE_INITIAL << i,
                                       payload=s.payload()))
              for i, (s, inserted) in enumerate(zip(m.stages, m.inserted, strict=False))]
    return decoder.build_scalable(stage_kind=1, grid=GRID, seed=SEED, capacity=SCALABLE_INITIAL, stages=stages)


def main(argv):
    outputs = ((OUT, render()), (BLOCKED_OUT, render_blocked()), (COUNTING_OUT, render_counting()),
               (SCALABLE_OUT, render_scalable()))
    if "--check" in argv:
        stale = [path.name for path, data in outputs if not path.exists() or path.read_bytes() != data]
        print("golden snapshots:", f"MISMATCH in {stale}" if stale else "committed files match the generator")
        return 1 if stale else 0
    for path, data in outputs:
        path.write_bytes(data)
        print(f"wrote {path.relative_to(ROOT)}: {len(data)} bytes, {decoder.popcount(data[128:-8])} bits set")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
