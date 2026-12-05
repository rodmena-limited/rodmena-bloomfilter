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

Eighteen, published with their number in the title ("01 - Introduction"):
`index` (Introduction, the home page), `getting-started`, `installation`, `concepts`,
`choosing-a-filter`, `keys-and-batch-calls`, `saving-and-sharing`, `threads-and-processes`,
`recipes`, `running-in-production`, `performance`, `limits-and-safety`,
`troubleshooting-and-faq`, `api-reference`, `how-it-works`, `versioning-and-support`,
`release-notes`, `glossary`. About 18,700 words; 52 `python` examples and 4 `pycon` sessions.

## Verification

- D2-D5 are held by `tests/test_docs.py` (34 tests). Written before the figures were checked, the
  tests found three errors in the draft: 43.2 for 43.1 bits per key at a rate of 1e-9, "40 % less"
  for a measured 36 %, and a check of `__or__` asked of the class where every class has one.
- D7: the checker's self-test passes; a machine-written sample gave three hits (comma tail,
  semicolon, stub sentence) and a plain one none but a literal "each". On the pages, 39 flagged
  sentences were rewritten; what remains flagged is "each" and "every" where they are literally
  true, and the terse cells of tables.
- D1, D5, D6: published on 2026-12-05 at 22:11 UTC with `tools/publish_docs.py publish`, once the
  owner had raised the application behind the key from Viewer to Editor (as Viewer, every create
  was refused with 403 although write and publish were among its ticked actions: the knowledge
  base grants what the role and the actions both allow). Ten pages created, published and ordered.
  `check`: 10 of 10 pages served from the public address, without the key, with their titles and
  their text. Looked at in a browser: headings, tables, code blocks and the links between pages
  render.
- The owner's reading of the first publication, the same evening: no introduction and no getting
  started in sight, and no order. All three were true of what a reader saw. The overview was
  titled with the package's name and stood seventh in the contents, the address of the space
  opened on "Saving and sharing", and there was no tutorial. Changed: the home page is titled
  "Introduction", a "Getting started" page follows it (install, first filter, the answer of `add`,
  batches, cost, saving, which class), and the contents read in order.
- The order needed a workaround. The public list of a space comes sorted by the documents' ids,
  whatever positions they were given (the workspace tree held 0 to 9 as sent). The publisher now
  deals the pages to the documents in the order of their ids: the first page lives in the document
  with the smallest id, and addresses, titles and texts are moved to fit. The public listing after
  that: Introduction, Getting started, Choosing a filter, Keys and batch calls, Saving and
  sharing, Threads and processes, API reference, Performance, Limits and safety, How it works,
  Release notes. `check`: 11 of 11 served. A page added later needs a new run of the tool, which
  may move every page to another document; the addresses stay.
- The owner's second reading: "proper enterprise level docs", titles numbered, and "you left me
  with a messy page". Added: Installation, Concepts, Recipes (ten), Running in production,
  Troubleshooting and FAQ, Versioning, support and licence, Glossary; an errors-by-call table in
  the API reference; the Introduction now groups all pages under Start here, Guides, Operating it
  and Reference. Published titles carry their number, added by the tool from the page order.
  A new test raises each documented error and compares its text with the troubleshooting page.
  `check`: 18 of 18 served. Looked at as a visitor: the landing address (the ordered, numbered
  list of pages) and the troubleshooting page (tables and escaped `|` render).
- What went wrong in the first publication, for the record: the pages were verified as served and
  never looked at as a first-time reader meets them.
- Still open:
  - The home page of the space is not set: the key is refused that setting (403), and the Space
    settings page of the knowledge base has no control for it. The address of the space shows the
    ordered list of pages; it does not open on the Introduction.
  - The sorting of the public list by document id is the knowledge base's own behaviour and has
    not been reported to its team yet.

## Not verified

- Every page was fetched; three were looked at in a browser (home, saving and sharing, and the
  contents list). The other seven were not looked at as rendered.
- No second reader has read the pages against the writing standard.
