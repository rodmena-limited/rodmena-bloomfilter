"""One adapter per rival library: its idiomatic fastest per-key and bulk calls.

Every per-key loop has the same shape (a `for` over a list, one call or one
operator per key), so interpreter overhead is equal on both sides of a
comparison. A missing capability returns None and the row is reported as n/a.
"""
import importlib


def loop_call(fn, keys):
    for k in keys:
        fn(k)


def loop_test(fn, keys):
    hits = 0
    for k in keys:
        if fn(k):
            hits += 1
    return hits


def loop_in(f, keys):
    hits = 0
    for k in keys:
        if k in f:
            hits += 1
    return hits


def loop_iadd(f, keys):
    for k in keys:
        f += k


class Adapter:
    name, module, kinds = "", "", ("bytes", "str", "int")

    def available(self):
        try:
            importlib.import_module(self.module)
        except ImportError:
            return False
        return True

    def make(self, capacity, fpr):
        raise NotImplementedError

    def adder(self, f, kind):
        return lambda keys: loop_call(f.add, keys)

    def tester(self, f, kind):
        return lambda keys: loop_in(f, keys)

    def updater(self, f, kind):
        return None

    def bits(self, f):
        return None


class RBloom(Adapter):
    name, module = "rbloom", "rbloom"

    def make(self, capacity, fpr):
        return importlib.import_module("rbloom").Bloom(capacity, fpr)

    def updater(self, f, kind):
        return f.update

    def bits(self, f):
        return f.size_in_bits


class FastBloomRs(Adapter):
    name, module = "fastbloom-rs", "fastbloom_rs"

    def make(self, capacity, fpr):
        return importlib.import_module("fastbloom_rs").BloomFilter(capacity, fpr)

    def adder(self, f, kind):
        fn = getattr(f, f"add_{kind}")
        return lambda keys: loop_call(fn, keys)

    def tester(self, f, kind):
        fn = getattr(f, f"contains_{kind}")
        return lambda keys: loop_test(fn, keys)

    def updater(self, f, kind):
        return getattr(f, f"add_{kind}_batch")

    def bits(self, f):
        return f.config().size()


class SimpleBloom(Adapter):
    name, module, kinds = "simplebloom", "simplebloom", ("str",)

    def make(self, capacity, fpr):
        return importlib.import_module("simplebloom").BloomFilter(capacity, fpr)

    def adder(self, f, kind):
        return lambda keys: loop_iadd(f, keys)

    def bits(self, f):
        return len(f._buffer) * 8


class PyBloomFilterMmap(Adapter):
    name, module = "pybloomfiltermmap3", "pybloomfilter"

    def make(self, capacity, fpr):
        return importlib.import_module("pybloomfilter").BloomFilter(capacity, fpr)

    def updater(self, f, kind):
        return f.update

    def bits(self, f):
        return f.num_bits


class PyBloomLive(Adapter):
    name, module = "pybloom-live", "pybloom_live"

    def make(self, capacity, fpr):
        return importlib.import_module("pybloom_live").BloomFilter(capacity, fpr)

    def bits(self, f):
        return f.num_bits


class Ours(Adapter):
    name, module = "rodmena-bloomfilter", "rodmena_bloomfilter"

    def make(self, capacity, fpr):
        return importlib.import_module("rodmena_bloomfilter").BloomFilter(capacity, fpr)

    def updater(self, f, kind):
        return f.update

    def bits(self, f):
        return f.num_bits


OURS = Ours()
ADAPTERS = {a.name: a for a in (RBloom(), FastBloomRs(), SimpleBloom(), PyBloomFilterMmap(), PyBloomLive())}
