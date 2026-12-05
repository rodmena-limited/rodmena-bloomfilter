# 16 - User documentation, published to the knowledge base

Ticket #16. Requested by the owner on 2026-12-05: "write proper documentation", for the public
space https://kb.rodmena.co.uk/docs/platform/rodmena-bloomfilter (workspace `platform`, space
`rodmena-bloomfilter`).

## EARS requirements

- **D1** (UBIQ) The user documentation shall be published as pages of the knowledge-base space
  `platform/rodmena-bloomfilter`, public at the address above, with a home page that links every
  other page; the Markdown source of each page shall be in `docs/` of the repository.
- **D2** (UBIQ) Every Python example in `docs/` shall run against the library and its assertions
  hold: `python` blocks as programs of their own, `pycon` blocks as interactive sessions whose
  output is compared.
- **D3** (UBIQ) Every public class, method, property and exception of the library shall appear in
  the API reference page under its own name.
- **D4** (UBIQ) Every figure in the documentation (sizes, rates, timings, ratios) shall be one
  recorded in `SPECS/` or `bench/baselines/`, or be computed by an example that the tests run.
- **D5** (EVENT) When `tools/publish_docs.py publish` runs, it shall create the pages that are
  missing, save the pages whose text differs (`If-Match` with the revision read), publish them,
  order them and set the home page; a second run shall change nothing. It shall read the key from
  the environment and never print it.
- **D6** (UBIQ) After publishing, every page fetched without credentials from the public address
  shall return its text (`tools/publish_docs.py check`).
- **D7** (UBIQ) The prose shall follow the house writing standard: the checker shown able to flag
  a machine-written sample, every flagged sentence reread, facts checked against the library.

## Synthesis

- Technical problems: (1) documentation that stays true to the code; (2) publishing to a
  versioned store with optimistic concurrency; (3) examples that are tested.
- Solution domains: the house knowledge base (REST, revisions with `If-Match`); execution of
  fenced examples (as `tests/test_readme.py` does for the README) and `doctest` for sessions; the
  house writing standard.
- Alternatives: Markdown in `docs/` and a standard-library publisher to the knowledge base
  [CHOSEN: the house system of record, a versioned source, tested examples]; Sphinx and Read the
  Docs [REJECTED: the knowledge base is prescribed for house documentation, and it would add a
  build dependency]; pages written only in the knowledge base's editor [REJECTED: no history in
  the repository, and examples that nothing runs].

## Pages

`index` (home), `choosing-a-filter`, `keys-and-batch-calls`, `saving-and-sharing`,
`threads-and-processes`, `api-reference`, `performance`, `limits-and-safety`, `how-it-works`,
`release-notes`. About 10,800 words; 22 `python` examples and 4 `pycon` sessions.

## Verification

- D2-D5 are held by `tests/test_docs.py` (34 tests). Written before the figures were checked, the
  tests found three errors in the draft: 43.2 for 43.1 bits per key at a rate of 1e-9, "40 % less"
  for a measured 36 %, and a check of `__or__` asked of the class where every class has one.
- D7: the checker's self-test passes; a machine-written sample gave three hits (comma tail,
  semicolon, stub sentence) and a plain one none but a literal "each". On the pages, 39 flagged
  sentences were rewritten; what remains flagged is "each" and "every" where they are literally
  true, and the terse cells of tables.
- D1, D6: **not done on 2026-12-05.** The key the owner supplied belongs to an application whose
  role is `viewer`: it reads, and `tools/publish_docs.py plan` runs against the live space (31
  changes planned), but creating a page is refused with 403. Raising the role is for a signed-in
  person. Once that is done: `set -a; . ./.env; set +a; python3 tools/publish_docs.py publish`
  and then `check`.

## Not verified

- Publishing and the public pages (see above).
- How the knowledge base renders the pages: tables, code blocks and links have been checked in
  the Markdown source only.
- No second reader has read the pages against the writing standard.
