#!/usr/bin/env python3
"""Publish docs/*.md to the knowledge base (SPEC D5, D6).

usage: publish_docs.py plan      what a publish would do; changes nothing
       publish_docs.py publish   create, save, publish, order, set the home page
       publish_docs.py check     fetch every page from the public address, without the key

The key and the place come from the environment (KB_BASE_URL, KB_WORKSPACE, KB_SPACE,
KB_API_KEY; `set -a; . ./.env; set +a`). The key is sent and never printed.

A page is one Markdown file. Its first line, `# Title`, is the page's title and the rest its
body; the file name without `.md` is its address. Links to other pages are written as
`(other-page.md)`, so that they work in the repository, and are sent as the public address.
"""
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
# The pages in the order a reader meets them. The first is the home page of the space.
PAGES = ["index", "choosing-a-filter", "keys-and-batch-calls", "saving-and-sharing", "threads-and-processes",
         "api-reference", "performance", "limits-and-safety", "how-it-works", "release-notes"]


def public_base(env):
    return f"{env['KB_BASE_URL']}/docs/{env['KB_WORKSPACE']}/{env['KB_SPACE']}"


def split_page(text):
    """(title, body) of a page's source: the title is its first line, `# Title`."""
    first, _, rest = text.partition("\n")
    if not first.startswith("# ") or not first[2:].strip():
        raise SystemExit(f"a page must begin with '# Title', not {first[:40]!r}")
    return first[2:].strip(), rest.lstrip("\n")


def rewrite_links(body, base, names):
    """`(page.md)` and `(page.md#part)` become the public address of that page."""
    def swap(match):
        name, anchor = match.group(1), match.group(2) or ""
        if name not in names:
            raise SystemExit(f"a link names {name}.md, which is not a page")
        return f"({base}{'' if name == 'index' else '/' + name}{anchor})"
    return re.sub(r"\(([a-z0-9-]+)\.md(#[A-Za-z0-9_-]+)?\)", swap, body)


def local_pages(env, docs=DOCS, names=PAGES):
    pages = []
    for name in names:
        title, body = split_page((docs / f"{name}.md").read_text())
        pages.append({"slug": name, "title": title, "body": rewrite_links(body, public_base(env), set(names))})
    return pages


def plan(pages, remote, home_id):
    """What has to be done, as a list of (action, slug). `remote` maps a slug to what the knowledge
    base holds: id, title, body, status, position. Nothing to do gives an empty list."""
    actions = []
    for position, page in enumerate(pages):
        have = remote.get(page["slug"])
        if have is None:
            actions += [("create", page["slug"]), ("publish", page["slug"]), ("move", page["slug"])]
            continue
        if (have["title"], have["body"]) != (page["title"], page["body"]):
            actions.append(("save", page["slug"]))
        if have["status"] != "public" or ("save", page["slug"]) in actions:
            actions.append(("publish", page["slug"]))
        if have["position"] != position:
            actions.append(("move", page["slug"]))
    first = remote.get(pages[0]["slug"]) if pages else None
    if pages and (first is None or first["id"] != home_id):
        actions.append(("home", pages[0]["slug"]))
    return actions


class Kb:
    def __init__(self, env):
        self.env = env
        self.api = f"{env['KB_BASE_URL']}/api/v1/t/{env['KB_WORKSPACE']}"

    def call(self, method, path, body=None, revision=None, key=True):
        headers = {"content-type": "application/json", "accept": "application/json",
                   "user-agent": "rodmena-bloomfilter-docs"}
        if key:
            headers["authorization"] = f"Bearer {self.env['KB_API_KEY']}"
        if revision is not None:
            headers["if-match"] = str(revision)
        url = path if path.startswith("http") else self.api + path
        request = urllib.request.Request(url, method=method, headers=headers,
                                         data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            raise SystemExit(f"{method} {path.split('?')[0]}: HTTP {error.code} {error.read()[:300]!r}") from None
        return json.loads(raw) if raw else None

    def document(self, doc_id):
        return self.call("GET", f"/documents/{doc_id}")

    def remote(self):
        """(slug -> what is held, the id of the space's home page)."""
        space = self.env["KB_SPACE"]
        listed = self.call("GET", f"/spaces/{space}/documents?limit=100")["documents"]
        tree = self.call("GET", f"/spaces/{space}/tree")["children"]
        order = {node["id"]: i for i, node in enumerate(tree)}
        held = {}
        for item in listed:
            doc = self.document(item["id"])
            version = doc.get("version") or {}
            held[doc["slug"]] = {"id": doc["id"], "title": doc["title"], "body": version.get("body_md", ""),
                                 "status": doc["status"], "revision": doc["revision"],
                                 "position": order.get(doc["id"], -1)}
        return held, self.call("GET", f"/spaces/{space}")["home_document_id"]


def environment():
    missing = [name for name in ("KB_BASE_URL", "KB_WORKSPACE", "KB_SPACE", "KB_API_KEY") if not os.environ.get(name)]
    if missing:
        raise SystemExit(f"not set: {', '.join(missing)} (set -a; . ./.env; set +a)")
    return {name: os.environ[name] for name in ("KB_BASE_URL", "KB_WORKSPACE", "KB_SPACE", "KB_API_KEY")}


def publish(kb, pages):
    held, home_id = kb.remote()
    actions = plan(pages, held, home_id)
    by_slug = {page["slug"]: page for page in pages}
    for action, slug in actions:
        page, position = by_slug[slug], [p["slug"] for p in pages].index(slug)
        if action == "create":
            doc = kb.call("POST", "/documents", {"space_key": kb.env["KB_SPACE"], "title": page["title"],
                                                 "body_md": page["body"], "slug": slug})
            held[slug] = {"id": doc["id"], "revision": doc["revision"]}
        elif action == "save":
            doc = kb.call("PUT", f"/documents/{held[slug]['id']}", {"title": page["title"], "body_md": page["body"],
                                                                 "change_summary": "from docs/ of the repository"},
                          revision=held[slug]["revision"])
            held[slug]["revision"] = doc["revision"]
        elif action == "publish":
            doc = kb.call("POST", f"/documents/{held[slug]['id']}/publish", {"status": "public"},
                          revision=held[slug]["revision"])
            held[slug]["revision"] = (doc or {}).get("revision", held[slug]["revision"])
        elif action == "move":
            kb.call("POST", f"/documents/{held[slug]['id']}/move", {"parent_id": None, "position": position})
            held[slug]["revision"] = kb.document(held[slug]["id"])["revision"]
        elif action == "home":
            try:
                kb.call("PUT", f"/spaces/{kb.env['KB_SPACE']}/home", {"document_id": held[slug]["id"]})
            except SystemExit as refused:  # a setting of the space: an editor's key may not change it
                print(f"home     {slug}: NOT SET ({refused}). A person sets it under Space settings.")
                continue
        print(f"{action:8} {slug}")
    print(f"publish: {len(actions)} change(s) to {public_base(kb.env)}")
    return 0


def phrase_of(body):
    """A sentence of the page's own prose, to look for in what the public address serves."""
    for line in body.splitlines():
        words = re.sub(r"[`*\[\]()]", "", line).strip()
        if len(words) > 60 and not words.startswith(("|", "#", ">", "-", "http")) and "http" not in words:
            return words[:60]
    raise SystemExit("a page has no line of prose to check for")


def check(kb, pages):
    """Every page, from the public address and without the key: status 200 and the page's own words."""
    public_api = f"{kb.env['KB_BASE_URL']}/api/v1/docs/{kb.env['KB_WORKSPACE']}/{kb.env['KB_SPACE']}"
    listed = {page["slug"] for page in kb.call("GET", public_api, key=False)["pages"]}
    bad = 0
    for page in pages:
        served = kb.call("GET", f"{public_api}/page/{page['slug']}", key=False)
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", json.dumps(served, ensure_ascii=False)))
        found = phrase_of(page["body"]).replace('"', '\\"') in text or phrase_of(page["body"]) in text
        ok = found and page["slug"] in listed and page["title"] in text
        bad += not ok
        print(f"{'ok     ' if ok else 'MISSING'} {page['slug']}: listed {page['slug'] in listed}, "
              f"title {page['title'] in text}, text {found}")
    print(f"check: {len(pages) - bad} of {len(pages)} pages served in public with their text")
    return 1 if bad else 0


def main(argv):
    if len(argv) != 2 or argv[1] not in ("plan", "publish", "check"):
        raise SystemExit(__doc__)
    env = environment()
    kb, pages = Kb(env), local_pages(env)
    print(f"workspace={env['KB_WORKSPACE']} space={env['KB_SPACE']} pages={len(pages)}")
    if argv[1] == "plan":
        actions = plan(pages, *kb.remote())
        for action, slug in actions:
            print(f"{action:8} {slug}")
        print(f"plan: {len(actions)} change(s)")
        return 0
    return publish(kb, pages) if argv[1] == "publish" else check(kb, pages)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
