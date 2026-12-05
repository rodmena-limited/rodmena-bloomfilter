#!/usr/bin/env python3
"""Generate the sizing table (SPEC 3.4): src/c/gen/rbf_sizing.inc.

The library sizes filters with integers only, from this table, so every
compiler and C library gives the same size for the same request. Nothing here
uses floating-point library functions: values are computed with 60-digit
decimal arithmetic and rounded in the safe direction.

Grid: g_j = 2^(-j/32), j = 32 .. 1360 (users may ask for j = 32 .. 960, i.e.
fpr 0.5 down to 2^-30; the rest is for Scalable stages).

Per grid point:
  grid double   the double nearest to g_j, written as a hex float
  Classic k     the k that minimises bits per key
  Classic bpk   -k / ln(1 - g_j^(1/k)) bits per key, as Q16 fixed point, rounded UP

Classic size in bits = ceil(n * bpk_q16 / 65536) + k, rounded up to a multiple of 64.
The "+ k" matters at small capacity: see exact_classic_fpr() and the tests.

Blocked (j = 128 .. 1360): bits per sector s in {1, 2, 3} and bits per key, the smallest
(Q16) whose false-positive rate is <= g_j when block loads are Poisson and sector occupancy
is exact; s is the one needing the fewest bits. Blocks = max(1, ceil(n * bpk_q16 / 65536 / 512)).
A float search only locates the answer; the answer itself is decided with the decimals.

It also writes tests/fixtures/sizing_golden.json: for a list of (capacity, fpr)
requests, the size every build must report (requirement C6).

usage: gen_sizing.py [--check]
"""
import decimal
import functools
import json
import math
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "src" / "c" / "gen" / "rbf_sizing.inc"
GOLDEN = ROOT / "tests" / "fixtures" / "sizing_golden.json"
GOLDEN_CAPACITIES = (1, 2, 7, 64, 1000, 12345, 10**5, 10**6, 10**7)
GOLDEN_FPRS = (0.5, 0.3, 0.1, 0.05, 0.01, 0.001, 1e-4, 1e-5, 1e-6, 1e-7, 1e-8, 1e-9, 2.0**-30)
J_MIN, J_USER_MAX, J_MAX = 32, 960, 1360
Q16 = 65536
D = decimal.Decimal
decimal.getcontext().prec = 60
LN2 = D(2).ln()


def grid_fpr(j):
    """g_j = 2^(-j/32) as a 60-digit Decimal."""
    return (-(D(j) / 32) * LN2).exp()


@functools.cache
def grid_double(j):
    """The double nearest to g_j."""
    return float(grid_fpr(j))


def classic_bits_per_key(j, k):
    return -D(k) / (1 - (-(D(j) / (32 * k)) * LN2).exp()).ln()


@functools.cache
def classic_row(j):
    """(k, bpk_q16) for grid point j: the k with the fewest bits per key.

    Bits per key has a single minimum in k, near log2(1/fpr) = j/32, so only a window
    around that is searched; the minimum landing on the window's edge would mean the
    window was too narrow, and is refused. (The tests compare against a full search.)
    """
    lo, hi = max(1, j // 32 - 3), j // 32 + 4
    k = min(range(lo, hi + 1), key=lambda c: classic_bits_per_key(j, c))
    if k == hi or (k == lo and lo > 1):
        raise AssertionError(f"k search window too narrow at j={j}")
    bpk_q16 = int((classic_bits_per_key(j, k) * Q16).to_integral_value(rounding=decimal.ROUND_CEILING))
    return k, bpk_q16


def classic_units(capacity, k, bpk_q16, plus_k=True):
    """Size in bits, as the library computes it (integers only)."""
    bits = -(-capacity * bpk_q16 // Q16) + (k if plus_k else 0)
    return -(-bits // 64) * 64


def exact_classic_fpr(m, k, n):
    """Exact false-positive probability of m bits after n keys of k uniform probes each.

    P(a new key's k probes all hit set bits) = E[(X / m)^k], X = number of set
    bits after k*n throws (the classical occupancy distribution, by recurrence).
    """
    dist = [1.0] + [0.0] * min(m, k * n)          # dist[x] = P(X = x)
    for _ in range(k * n):
        nxt = [0.0] * len(dist)
        for x, p in enumerate(dist):
            if p:
                nxt[x] += p * x / m                # lands on a set bit
                if x + 1 < len(nxt):
                    nxt[x + 1] += p * (m - x) / m  # sets a new one
        dist = nxt
    return sum(p * (x / m) ** k for x, p in enumerate(dist))


# --- Blocked (SPEC 3.3, 3.4) ---------------------------------------------------------------
# A block is 8 sectors of 64 bits; a key sets s bits (with replacement) in every sector of one
# block. A block that holds L keys has therefore had s*L uniform throws into each sector.
BLOCKED_J_MIN = 128          # Blocked is refused above fpr 2^-4: it would cost 15 % and more
BLOCKED_BPK_LIMIT = 2**24    # capacity <= 2^40 times a smaller bpk_q16 cannot overflow 64 bits


@functools.cache
def _distinct(r):
    """P(d distinct values among r uniform draws from 64), for d = 0 .. r."""
    dist = [D(1)] + [D(0)] * r
    for _ in range(r):
        dist = [dist[d] * d / 64 + (dist[d - 1] * (65 - d) / 64 if d else 0) for d in range(r + 1)]
    return dist


@functools.cache
def _all_set(d, t):
    """P(d given bits of a sector are all set after t throws), by inclusion-exclusion."""
    return sum((-1) ** i * math.comb(d, i) * (D(64 - i) / 64) ** t for i in range(d + 1))


@functools.cache
def sector_moment(r, t):
    """E[(X/64)^r], X = set bits of a sector after t throws: the probability that r uniform
    positions (with replacement) all land on set bits."""
    return sum((p * _all_set(d, t) for d, p in enumerate(_distinct(r)) if p), D(0))


@functools.cache
def blocked_block_fpr(s, load):
    """False-positive probability of a block that holds `load` keys."""
    return sector_moment(s, s * load) ** 8


@functools.cache
def blocked_fpr(s, bpk_q16):
    """False-positive rate at bpk_q16 / 65536 bits per key: block loads are Poisson with mean
    512 / bits-per-key. Whatever probability the sum leaves out is counted as certain false
    positives, so the result never understates."""
    lam = D(512 * Q16) / bpk_q16
    weight, total, mass, load = (-lam).exp(), D(0), D(0), 0
    while load <= lam or weight > D("1e-45"):
        total += weight * blocked_block_fpr(s, load)
        mass += weight
        load += 1
        weight = weight * lam / load
    return total + max(D(0), 1 - mass)


@functools.cache
def _block_floats(s):
    return [float(blocked_block_fpr(s, load)) for load in range(600)]


def _blocked_fpr_estimate(s, bpk_q16):
    """blocked_fpr() in floats: only used to find where to look."""
    lam = 512 * Q16 / bpk_q16
    weight, total = math.exp(-lam), 0.0
    for load, value in enumerate(_block_floats(s)):
        total += weight * value
        weight *= lam / (load + 1)
        if load > lam and weight < 1e-30:
            break
    return total


@functools.cache
def _blocked_bpk_q16(j, s):
    """Smallest bpk_q16 at which s bits per sector meet grid point j, or None if none below the limit."""
    target, lo, hi = grid_fpr(j), 4 * Q16, BLOCKED_BPK_LIMIT - 1
    if blocked_fpr(s, hi) > target:
        return None
    while lo < hi:                                   # a float search for the neighbourhood ...
        mid = (lo + hi) // 2
        lo, hi = (lo, mid) if _blocked_fpr_estimate(s, mid) <= float(target) else (mid + 1, hi)
    while blocked_fpr(s, lo) > target:               # ... settled with the exact figures
        lo += 1
    while blocked_fpr(s, lo - 1) <= target:
        lo -= 1
    return lo


@functools.cache
def blocked_row(j):
    """(s, bpk_q16) for grid point j: the s that needs the fewest bits; the smaller s on a tie."""
    bpk_q16, s = min((b, s) for s in (1, 2, 3) if (b := _blocked_bpk_q16(j, s)) is not None)
    return s, bpk_q16


def blocked_units(capacity, bpk_q16):
    """Number of 512-bit blocks, as the library computes it (integers only)."""
    return max(1, -(-capacity * bpk_q16 // (Q16 * 512)))


def _block_load_moments(nblocks, s, n):
    """(E[V], E[V^2]) for V = the false-positive probability of one block of a filter that holds
    n keys in nblocks blocks: the load of a block is binomial(n, 1/nblocks)."""
    if nblocks == 1:
        return float(blocked_block_fpr(s, n)), float(sector_moment(2 * s, s * n) ** 8)
    p, mean, square = 1 / nblocks, 0.0, 0.0
    weight = (1 - p) ** n
    for load in range(n + 1):
        if weight > 1e-40:
            mean += weight * float(blocked_block_fpr(s, load))
            square += weight * float(sector_moment(2 * s, s * load) ** 8)
        weight *= (n - load) / (load + 1) * p / (1 - p)
    return mean, square


def exact_blocked_fpr(nblocks, s, n):
    """False-positive probability of a filter of nblocks blocks holding n keys."""
    return _block_load_moments(nblocks, s, n)[0]


def blocked_cv(s, nblocks, n):
    """Standard deviation, relative to the mean, of the rate computed from the bits of one
    filter (the mean over its blocks of each block's false-positive probability)."""
    mean, square = _block_load_moments(nblocks, s, n)
    return (max(0.0, square / mean**2 - 1) / nblocks) ** 0.5


def round_to_grid(request):
    """Grid index of the largest grid value <= request (both as doubles, as the library compares)."""
    return next(j for j in range(J_MIN, J_USER_MAX + 1) if grid_double(j) <= request)


def golden_rows():
    """Requests and the answers every build must give. Floats travel as hex strings: exact."""
    out = []
    for fpr in GOLDEN_FPRS:
        j = round_to_grid(fpr)
        k, bpk_q16 = classic_row(j)
        s, blocked_bpk = blocked_row(j) if j >= BLOCKED_J_MIN else (None, None)
        out += [{"capacity": n, "fpr": fpr.hex(), "grid": j, "grid_fpr": grid_double(j).hex(),
                 "num_hashes": k, "num_bits": classic_units(n, k, bpk_q16),
                 "blocked": s and {"bits_per_sector": s, "num_blocks": blocked_units(n, blocked_bpk)}}
                for n in GOLDEN_CAPACITIES]
    return out


def render_golden():
    return json.dumps(golden_rows(), indent=1) + "\n"


def rows():
    return [(j, grid_double(j), *classic_row(j)) for j in range(J_MIN, J_MAX + 1)]


def render(table):
    lines = [
        "/* Sizing table (SPEC 3.4). GENERATED by tools/gen_sizing.py - do not edit.",
        " * Index = grid index j - RBF_GRID_MIN; g_j = 2^(-j/32). */",
        f"#define RBF_GRID_MIN {J_MIN}",
        f"#define RBF_GRID_USER_MAX {J_USER_MAX}",
        f"#define RBF_GRID_MAX {J_MAX}",
        "",
        "/* The double nearest to g_j. */",
        "static const double rbf_grid_fpr_table[RBF_GRID_MAX - RBF_GRID_MIN + 1] = {",
    ]
    lines += [f"    {g.hex()}, /* j = {j} */" for j, g, _, _ in table]
    lines += ["};", "", "/* Classic: number of probes k. */",
              "static const uint8_t rbf_classic_k_table[RBF_GRID_MAX - RBF_GRID_MIN + 1] = {"]
    lines += ["    " + ", ".join(str(k) for _, _, k, _ in table[i:i + 24]) + "," for i in range(0, len(table), 24)]
    lines += ["};", "", "/* Classic: bits per key, Q16 fixed point, rounded up. */",
              "static const uint32_t rbf_classic_bpk_q16_table[RBF_GRID_MAX - RBF_GRID_MIN + 1] = {"]
    lines += ["    " + ", ".join(str(b) for _, _, _, b in table[i:i + 10]) + "," for i in range(0, len(table), 10)]
    blocked = [blocked_row(j) for j in range(BLOCKED_J_MIN, J_MAX + 1)]
    lines += ["};", "", "/* Blocked (index = j - RBF_BLOCKED_GRID_MIN): bits set per sector, s. */",
              f"#define RBF_BLOCKED_GRID_MIN {BLOCKED_J_MIN}",
              "static const uint8_t rbf_blocked_s_table[RBF_GRID_MAX - RBF_BLOCKED_GRID_MIN + 1] = {"]
    lines += ["    " + ", ".join(str(s) for s, _ in blocked[i:i + 24]) + "," for i in range(0, len(blocked), 24)]
    lines += ["};", "", "/* Blocked: bits per key, Q16 fixed point: the smallest that meets g_j under the",
              " * exact block-load model (Poisson block loads, exact sector occupancy). */",
              "static const uint32_t rbf_blocked_bpk_q16_table[RBF_GRID_MAX - RBF_BLOCKED_GRID_MIN + 1] = {"]
    lines += ["    " + ", ".join(str(b) for _, b in blocked[i:i + 10]) + "," for i in range(0, len(blocked), 10)]
    lines += ["};", ""]
    return "\n".join(lines)


def main(argv):
    outputs = ((OUT, render(rows())), (GOLDEN, render_golden()))
    if "--check" in argv:
        stale = [str(path.relative_to(ROOT)) for path, text in outputs if not path.exists() or path.read_text() != text]
        print("sizing:", f"MISMATCH in {stale}" if stale else "committed files match the generator")
        return 1 if stale else 0
    for path, text in outputs:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        print(f"wrote {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
