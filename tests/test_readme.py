"""The README's examples run, and the numbers it states are the library's (A9)."""
import os
import pathlib
import re

import pytest

from rodmena_bloomfilter import BlockedBloomFilter, BloomFilter, CountingBloomFilter, ScalableBloomFilter

README = (pathlib.Path(__file__).resolve().parent.parent / "README.md").read_text()
EXAMPLES = re.findall(r"```python\n(.*?)```", README, flags=re.DOTALL)


def test_the_readme_has_its_examples():
    assert len(EXAMPLES) == 4 and all("assert " in example for example in EXAMPLES)
    assert sum(example.count("assert ") for example in EXAMPLES) == 8


# What each example leaves behind, looked at from outside it (its own asserts ran as it ran).
LEFT_BEHIND = [
    lambda ns: "alice@example.com" in ns["seen"] and ns["seen"].capacity == 1_000_000,
    lambda ns: ns["log"].num_stages == 6 and ns["fast"].count_fixed(bytes(8), 8, domain="int") == 1
    and "token-1" not in ns["sessions"],
    lambda ns: ns["f"].count_fixed(ns["ids"], 8, domain="int") == 100_000,
    lambda ns: ns["again"].to_bytes() == ns["f"].to_bytes() and ns["live"].closed is True
    and sorted(os.listdir(ns["folder"])) == ["filter.rbf", "filter.snap"],
]


@pytest.mark.parametrize("number", range(4))
def test_an_example_of_the_readme_runs_and_its_asserts_hold(number):
    namespace = {"__name__": "readme"}
    exec(compile(EXAMPLES[number], f"README.md example {number + 1}", "exec"), namespace)
    assert LEFT_BEHIND[number](namespace) is True


def test_the_numbers_the_readme_states():
    # "9.6 at 1 %, 14.4 at 0.1 %" bits per key
    assert round(BloomFilter(10**6, 0.01).num_bits / 10**6, 1) == 9.6
    assert round(BloomFilter(10**6, 0.001).num_bits / 10**6, 1) == 14.4
    # "BloomFilter(n, 0.01).fpr is 0.00991", "at most 2.1 % tighter than asked"
    assert round(BloomFilter(1000, 0.01).fpr, 5) == 0.00991
    assert all(0.979 * asked <= BloomFilter(10, asked).fpr <= asked for asked in (0.5, 0.3, 0.01, 0.001, 1e-6, 1e-9))
    # Blocked: "about 5 % at 1 %, 19 % at 1e-4, 88 % at 1e-9" more memory
    for fpr, more in ((0.01, 0.05), (1e-4, 0.19), (1e-9, 0.88)):
        ratio = BlockedBloomFilter(10**6, fpr).size_in_bytes / BloomFilter(10**6, fpr).size_in_bytes
        assert abs(ratio - 1 - more) < 0.01
    with pytest.raises(ValueError):
        BlockedBloomFilter(10, 0.1)                        # "fpr at most 2**-4"
    assert BlockedBloomFilter(10, 2.0**-4).fpr == 2.0**-4
    # Counting: "4 times the memory of BloomFilter"
    ratio = CountingBloomFilter(10**6, 0.01).size_in_bytes / BloomFilter(10**6, 0.01).size_in_bytes
    assert abs(ratio - 4) < 0.001
    # Scalable: "with an initial capacity of 1,000 that is after about 2 x 10^12 keys" - the stages that fit 2**40
    fits = [i for i in range(40) if 1000 << i <= 2**40]
    assert len(fits) == 31 and 1.9e12 < sum(1000 << i for i in fits) < 2.3e12
    f = ScalableBloomFilter(1000, 0.01)
    assert f.fpr == BloomFilter(1000, 0.01).fpr
    # "A str is hashed as its UTF-8 bytes ... an int is never the same key as its text"
    g = BloomFilter(100)
    g.add("abc")
    g.add(7)
    assert b"abc" in g and "7" not in g and b"\x07" not in g
