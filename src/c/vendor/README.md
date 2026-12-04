# Vendored code

| File | Upstream | Version | SHA-256 |
|---|---|---|---|
| `xxhash.h` | https://github.com/Cyan4973/xxHash (`xxhash.h`) | v0.8.3 | `17973c0dc49d9854ca26caa191f0e12f7a424b68858d9a78de3860d959d85e4b` |

`xxhash.h` is byte-identical to the upstream release file (checked by
`tests/test_vendor.py`). It is BSD 2-Clause licensed; the licence text is at
the top of the file. It is included once, from `src/c/core/rbf_hash.c`, with
`XXH_INLINE_ALL`, so no xxHash symbol is exported from the extension.

Never edit a vendored file. To upgrade: replace the file, update this table
and `NOTICE`, and re-run the known-answer tests. XXH3 output is stable across
0.8.x releases; a change in output would need a new scheme id (SPEC 4).
