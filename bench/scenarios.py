"""The frozen benchmark scenario table (SPEC 7). Changing it needs a spec change.

Must-win rows: every rival x key kind x operation below, at equal (capacity, fpr).
Key objects are created fresh for every pass, so no library can reuse a hash
value that CPython cached on the key object.
"""
CAPACITY = 100_000
FPR = 0.01
KEY_KINDS = ("bytes", "str", "int")            # 16-byte bytes, 16-character str, 63-bit int
OPERATIONS = ("add", "hit", "miss", "update")  # one call per key, except update: one bulk call
RIVALS = ("rbloom", "fastbloom-rs", "simplebloom", "pybloomfiltermmap3", "pybloom-live")
REPETITIONS = 15
CHUNK = 2_000                                  # keys per measured call; update = one bulk call per chunk
MASK63 = (1 << 63) - 1


def make_keys(kind, start, count):
    """`count` distinct fresh key objects; ranges that do not overlap give disjoint keys."""
    ids = range(start, start + count)
    if kind == "bytes":
        return [b"%016d" % i for i in ids]
    if kind == "str":
        return [f"{i:016d}" for i in ids]
    if kind == "int":
        return [((i + 1) * 0x9E3779B97F4A7C15) & MASK63 for i in ids]   # odd multiplier: a bijection
    raise ValueError(f"unknown key kind {kind!r}")
