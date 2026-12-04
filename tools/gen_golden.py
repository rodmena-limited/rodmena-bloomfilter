#!/usr/bin/env python3
"""Generate tests/fixtures/classic_golden.bin: the snapshot every build must produce (C9).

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


def main(argv):
    data = render()
    if "--check" in argv:
        same = OUT.exists() and OUT.read_bytes() == data
        print("classic golden:", "committed file matches the generator" if same else "MISMATCH")
        return 0 if same else 1
    OUT.write_bytes(data)
    print(f"wrote {OUT.relative_to(ROOT)}: {len(data)} bytes, {decoder.popcount(data[128:-8])} bits set")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
