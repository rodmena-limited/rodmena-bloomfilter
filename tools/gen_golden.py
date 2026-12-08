#!/usr/bin/env python3
"""Generate tests/fixtures/classic_golden.bin, blocked_golden.bin, counting_golden.bin and
scalable_golden.bin: the snapshots every build must produce (C9). And canonical_golden.json: for
each logical type of the lake kernel's contract, values, the bytes hashed for them, and the
snapshots of a Classic and a Blocked filter that were given those bytes (SPEC 17 L3).

Nothing here comes from the library. The bits come from the pure-Python
reference model, the layout from the independent decoder, the checksums from
the PyPI xxhash package, and the size from the sizing fixture.

usage: gen_golden.py [--check]
"""
import json
import pathlib
import struct
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from reference import canonical, decoder, model  # noqa: E402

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
CANONICAL_OUT = ROOT / "tests" / "fixtures" / "canonical_golden.json"
CANONICAL_CAPACITY = 64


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


def stored_values():
    """{type name: [(what it is, stored bytes)]}: the edges of every type of the contract's table."""
    def ints(fmt, values):
        return [(str(v), struct.pack(fmt, v)) for v in values]

    def floats(fmt, values, bits_fmt, nans):
        named = [(repr(v), struct.pack(fmt, v)) for v in values]
        return named + [(f"NaN {bits:#x}", struct.pack(bits_fmt, bits)) for bits in nans]
    i32 = [0, 1, -1, -2**31, 2**31 - 1, 123456789, -123456789, 65536]
    i64 = [0, 1, -1, -2**63, 2**63 - 1, 2**32, -2**32 - 1, -2**31, 2**31 - 1]
    strings = ["", "a", "abc", "é", "€", "\U0001f600", "naïve café", "日本語", "\0", "x" * 300]
    return {
        "BOOL": [("false", b"\0"), ("true", b"\1")],
        "INT32": ints("<i", i32),
        "INT64": ints("<q", i64),
        "UINT32": ints("<I", [0, 1, 2**31 - 1, 2**31, 2**32 - 1, 123456789]),
        "UINT64": ints("<Q", [0, 1, 2**32, 2**63, 2**64 - 1, 2**32 - 1]),
        "FLOAT32": floats("<f", [0.0, -0.0, 1.5, -1.5, 0.1, 1e-45, 3.4028234663852886e38, float("inf"),
                                 float("-inf")], "<I", [0x7FC00000, 0x7F800001, 0xFFC12345]),
        "FLOAT64": floats("<d", [0.0, -0.0, 1.5, -1.5, 0.1, 5e-324, 1.7976931348623157e308, float("inf"),
                                 float("-inf")], "<Q", [0x7FF8000000000000, 0x7FF0000000000001, 0xFFF8000000000001]),
        "DECIMAL": ints("<q", [0, 1, -1, 12345, 10**18 - 1, -(10**18 - 1)]),
        "DATE": ints("<i", [0, 1, -1, 20000, -2**31, 2**31 - 1]),
        "TIMESTAMP_MICROS": ints("<q", [0, 1, -1, 1_700_000_000_000_000, -2**63, 2**63 - 1]),
        "STRING": [(repr(s) if len(s) < 20 else "'x' * 300", s.encode("utf-8")) for s in strings],
        "BINARY": [(f"{len(b)} byte(s)", b) for b in (b"", b"\0", b"\xff", b"abc", bytes(range(256)))],
    }


def render_canonical():
    """The text of canonical_golden.json. The filters are BloomFilter(64, 0.01, seed=SEED) and
    BlockedBloomFilter(64, 0.01, seed=SEED), sized by the generator, with a type's bytes added in order."""
    import gen_sizing
    k, bpk_q16 = gen_sizing.classic_row(GRID)
    units = gen_sizing.classic_units(CANONICAL_CAPACITY, k, bpk_q16)
    s, blocked_bpk_q16 = gen_sizing.blocked_row(GRID)
    nblocks = gen_sizing.blocked_units(CANONICAL_CAPACITY, blocked_bpk_q16)
    types = []
    for name, values in stored_values().items():
        hashed = [canonical.canonical_bytes(name, stored) for _, stored in values]
        classic, blocked = model.ClassicModel(units, k, SEED), model.BlockedModel(nblocks, s, SEED)
        for key in hashed:
            classic.add(key)
            blocked.add(key)
        common = {"grid": GRID, "seed": SEED, "capacity": CANONICAL_CAPACITY}
        types.append({
            "code": canonical.CODES[name], "type": name, "hashed_width": canonical.hashed_width(name),
            "values": [{"value": what, "stored": stored.hex(), "hashed": key.hex()}
                       for (what, stored), key in zip(values, hashed, strict=True)],
            "classic": decoder.build(k=k, payload=classic.payload(), **common).hex(),
            "blocked": decoder.build(kind=2, k=s, units=nblocks, payload=blocked.payload(), **common).hex(),
        })
    document = {
        "contract": "lake-kernel spec/COMMON-CONTRACT.md v1.0 (commit 963149c), section 4, Logical types",
        "note": "stored and hashed are bytes in hex, integers and floats little-endian. hashed is what is given "
                "to the filter as a bytes key. classic and blocked are to_bytes() of a filter given the hashed "
                "bytes of a type in order.",
        "filter": {"capacity": CANONICAL_CAPACITY, "fpr": 0.01, "seed": SEED},
        "types": types,
    }
    return json.dumps(document, indent=1, ensure_ascii=True) + "\n"


def main(argv):
    outputs = ((OUT, render()), (BLOCKED_OUT, render_blocked()), (COUNTING_OUT, render_counting()),
               (SCALABLE_OUT, render_scalable()), (CANONICAL_OUT, render_canonical().encode()))
    if "--check" in argv:
        stale = [path.name for path, data in outputs if not path.exists() or path.read_bytes() != data]
        print("golden snapshots:", f"MISMATCH in {stale}" if stale else "committed files match the generator")
        return 1 if stale else 0
    for path, data in outputs:
        path.write_bytes(data)
        bits = "" if path.suffix == ".json" else f", {decoder.popcount(data[128:-8])} bits set"
        print(f"wrote {path.relative_to(ROOT)}: {len(data)} bytes{bits}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
