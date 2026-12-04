"""rodmena_bloomfilter: Bloom filter family with a C core.

Zero runtime dependencies. See the project README for guarantees and limits.
"""
from . import _ext as _ext
from ._ext import BloomFilter, CorruptFilterError
from ._version import __version__

__all__ = ["BloomFilter", "CorruptFilterError", "__version__"]
