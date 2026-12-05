"""Pure-Python reference model of scheme 1 (SPEC 3.1-3.3).

Written from the spec, before the C filters exist, and kept deliberately
naive: Python integers, no shared code with the library. The C core is tested
against it. It needs the PyPI `xxhash` package (a test-only dependency).

Sizing (SPEC 3.4) is not modelled here: every model takes its parameters
(units, k, s, nblocks) explicitly; the sizing tables get their own generator.
"""
import xxhash

MASK64 = (1 << 64) - 1
MASK32 = (1 << 32) - 1
PROBE_MIX = 0x9E3779B97F4A7C15
BLOCKED_C = (0x730906C3, 0x34295163, 0x099F2713, 0xABFAA581,
             0x1C1D8621, 0x6FAF7D23, 0x4F6F1DC1, 0xA3383E13)
BYTES, INT, BIGINT = 0, 1, 2
TAG1 = (0xE4C6620D617E5ED2, 0xD0BBFD3DE305DFC0, 0x50C1A8C3B447FAB3)
TAG2 = (0x10B43F819D034B02, 0xF2114CBCE335062B, 0x81B0E410A8381C76)


def canonical(key):
    """(domain, bytes hashed) for a key; TypeError for anything unsupported."""
    if isinstance(key, int):                      # bool included
        if -(1 << 63) <= key < (1 << 63):
            return INT, key.to_bytes(8, "little", signed=True)
        magnitude = key if key >= 0 else ~key
        return BIGINT, key.to_bytes(magnitude.bit_length() // 8 + 1, "little", signed=True)
    if isinstance(key, str):
        return BYTES, key.encode("utf-8")         # a lone surrogate raises UnicodeEncodeError
    try:
        view = memoryview(key)
    except TypeError:
        raise TypeError(f"unsupported key type: {type(key).__name__}") from None
    if view.itemsize != 1 or not view.c_contiguous:
        raise TypeError("buffer keys must be C-contiguous with one-byte items")
    return BYTES, view.tobytes()


def hash_pair(key, seed=0):
    """(h1, h2) after the domain tags."""
    domain, data = canonical(key)
    digest = xxhash.xxh3_128_intdigest(data, seed=seed)
    return (digest & MASK64) ^ TAG1[domain], (digest >> 64) ^ TAG2[domain]


def classic_positions(h1, h2, k, units):
    out = []
    for i in range(k):
        x = (h1 + i * (h2 | 1)) & MASK64
        x ^= x >> 32
        x = (x * PROBE_MIX) & MASK64
        out.append((x * units) >> 64)
    return out


def blocked_positions(h1, h2, s, nblocks):
    """Absolute bit positions (block * 512 + sector * 64 + bit), 8 * s of them."""
    block = (h1 * nblocks) >> 64
    out = []
    for j in range(8):
        x = (h2 & MASK32) if j < 4 else (h2 >> 32)
        p = (x * BLOCKED_C[j]) & MASK32
        bits = (p >> 26, (p >> 20) & 63, (p >> 14) & 63)[:s]
        out += [block * 512 + j * 64 + b for b in bits]
    return out


class _BitModel:
    """A bit set stored in one Python integer."""

    def __init__(self, num_bits, seed):
        self.num_bits, self.seed, self.bits = num_bits, seed, 0

    def _positions(self, key):
        raise NotImplementedError

    def add(self, key):
        """True if the key was definitely absent (some bit was newly set)."""
        mask = 0
        for pos in self._positions(key):
            mask |= 1 << pos
        absent = self.bits & mask != mask
        self.bits |= mask
        return absent

    def __contains__(self, key):
        return all(self.bits >> pos & 1 for pos in self._positions(key))

    def payload(self):
        """The payload as stored: little-endian 64-bit words."""
        return self.bits.to_bytes(self.num_bits // 8, "little")


class ClassicModel(_BitModel):
    def __init__(self, units, k, seed=0):
        assert units % 64 == 0 and 1 <= k <= 255
        super().__init__(units, seed)
        self.units, self.k = units, k

    def _positions(self, key):
        return classic_positions(*hash_pair(key, self.seed), self.k, self.units)


class BlockedModel(_BitModel):
    def __init__(self, nblocks, s, seed=0):
        assert nblocks >= 1 and s in (1, 2, 3)
        super().__init__(nblocks * 512, seed)
        self.nblocks, self.s = nblocks, s

    def _positions(self, key):
        return blocked_positions(*hash_pair(key, self.seed), self.s, self.nblocks)


class CountingModel:
    """4-bit counters; `add` sticks at 15; `remove` refuses a key with a zero counter."""

    def __init__(self, units, k, seed=0):
        assert units % 16 == 0 and 1 <= k <= 255
        self.units, self.k, self.seed = units, k, seed
        self.counters = [0] * units

    def _positions(self, key):
        return classic_positions(*hash_pair(key, self.seed), self.k, self.units)

    def add(self, key):
        positions = self._positions(key)
        absent = any(self.counters[p] == 0 for p in positions)
        for p in positions:                       # once per probe, repeats included
            if self.counters[p] < 15:
                self.counters[p] += 1
        return absent

    def remove(self, key):
        positions = self._positions(key)
        if any(self.counters[p] == 0 for p in positions):
            return False
        for p in positions:
            if 1 <= self.counters[p] <= 14:
                self.counters[p] -= 1
        return True

    def __contains__(self, key):
        return all(self.counters[p] for p in self._positions(key))

    def payload(self):
        """Counter `pos` is nibble `pos & 15` of little-endian word `pos >> 4`."""
        out = bytearray(self.units // 2)
        for pos, c in enumerate(self.counters):
            out[pos >> 1] |= c << (4 * (pos & 1))
        return bytes(out)


class ScalableModel:
    """A row of Classic or Blocked models: stage i holds `initial << i` keys at grid `grid + 88 + 8i`.
    A key reported by any stage is not inserted; otherwise it goes into the last stage, and a new
    stage is opened first if the last has taken as many keys as it holds.

    `stage(capacity, grid)` makes the empty model for a stage - its size comes from the caller
    (the sizing generator), not from here."""

    def __init__(self, initial, grid, stage):
        self.initial, self.grid, self._stage = initial, grid, stage
        self.stages, self.inserted = [], []
        self._open()

    def _open(self):
        i = len(self.stages)
        self.stages.append(self._stage(self.initial << i, self.grid + 88 + 8 * i))
        self.inserted.append(0)

    def __contains__(self, key):
        return any(key in stage for stage in self.stages)

    def add(self, key):
        if key in self:
            return False
        if self.inserted[-1] >= self.initial << (len(self.stages) - 1):
            self._open()
        self.stages[-1].add(key)
        self.inserted[-1] += 1
        return True
