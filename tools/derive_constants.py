#!/usr/bin/env python3
"""Where the scheme-1 constants come from (SPEC 3.3 and 5).

Nothing is hand-picked. Every constant is read off SHA-256 of a fixed label:

  stream(label)   = SHA-256(label + ":0") || SHA-256(label + ":1") || ...
                    cut into big-endian words
  domain tags     = first six 64-bit words of the tag label
  Blocked C[0..7] = first eight 32-bit words of the label for attempt N, each
                    OR 1, where N is the smallest attempt whose constants pass
                    the vetting rule. Attempt 0 fails it; attempt 1 passes.

usage: derive_constants.py [--full]     (--full also vets at w = 32: minutes)
"""
import hashlib
import pathlib
import struct
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
TAG_LABEL = "rodmena-bloomfilter scheme 1 domain tags"
BLOCKED_LABEL = "rodmena-bloomfilter scheme 1 blocked sector constants #{attempt}"
# width -> (max V over sector pairs, max V over sector triples)
LIMITS = {32: (0.001, 0.05), 26: (0.001, 0.05), 20: (0.06, 4.0)}


def stream(label, count, fmt):
    """The first `count` big-endian words (struct code `fmt`) of the label's stream."""
    out, counter, per_block = [], 0, 32 // struct.calcsize(fmt)
    while len(out) < count:
        block = hashlib.sha256(f"{label}:{counter}".encode()).digest()
        out += struct.unpack(">" + fmt * per_block, block)
        counter += 1
    return out[:count]


def domain_tags():
    """(T1[BYTES], T2[BYTES], T1[INT], T2[INT], T1[BIGINT], T2[BIGINT])."""
    return tuple(stream(TAG_LABEL, 6, "Q"))


def blocked_candidates(attempt):
    return tuple(c | 1 for c in stream(BLOCKED_LABEL.format(attempt=attempt), 8, "I"))


def build_vetter(out_dir, cc="gcc"):
    binary = pathlib.Path(out_dir) / "vet_constants"
    subprocess.run([cc, "-O3", "-pthread", str(ROOT / "tests" / "c" / "vet_constants.c"), "-o", str(binary)],
                   check=True)
    return binary


def vet(binary, width, half):
    """{"pairs": V, "triples": V} for four constants at one width."""
    out = subprocess.run([str(binary), str(width), *(f"{c:08x}" for c in half)],
                         capture_output=True, text=True, check=True).stdout
    return {k: float(v) for k, v in (field.split("=") for field in out.split())}


def failures(binary, constants, widths=(20, 26)):
    """Vetting-rule violations of an eight-constant set, as readable strings."""
    bad = [f"C[{j}] = {c:#x} is even" for j, c in enumerate(constants) if c % 2 == 0]
    for name, half in (("C[0..3]", constants[:4]), ("C[4..7]", constants[4:])):
        for w in widths:
            v, (pair_max, triple_max) = vet(binary, w, half), LIMITS[w]
            if v["pairs"] > pair_max:
                bad.append(f"{name} w={w}: pairs V {v['pairs']:.6f} > {pair_max}")
            if v["triples"] > triple_max:
                bad.append(f"{name} w={w}: triples V {v['triples']:.6f} > {triple_max}")
    return bad


def main(argv):
    widths = (20, 26, 32) if "--full" in argv else (20, 26)
    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    binary = build_vetter(out)
    attempt = 0
    while True:
        constants = blocked_candidates(attempt)
        bad = failures(binary, constants, widths)
        print(f"attempt {attempt}: {' '.join(f'{c:08X}' for c in constants)}  "
              f"{'PASS' if not bad else 'rejected: ' + '; '.join(bad)}")
        if not bad:
            break
        attempt += 1
    print("domain tags:", " ".join(f"{t:016X}" for t in domain_tags()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
