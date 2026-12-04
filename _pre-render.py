#!/usr/bin/env python3
"""
Quarto pre-render script:
1. Auto-renames writing notes to YYYY-MM-DD[-N].qmd and syncs their title: field.
2. Propagates Zotero tags from cited references into writing note frontmatter.
3. Auto-generates and updates source notes in garden/sources/ from a Better BibTeX
   JSON export of the Zotero library (_bib/library.json).

Registered in _quarto.yml as:
  project:
    pre-render: _pre-render.py

Source notes are generated for every garden key: each key cited in a writing note,
plus each key promoted into garden/_garden.json during intake. They are rebuilt whole
on every local render. "Related to" comes from Zotero Related Items (dc:relation, read
from SQLite) and from the registry; "Tags" shows the vocabulary tags of garden/_tags.json.

garden/links.json is built from committed files only (notes, source-note frontmatter,
registry, vocabulary), so CI, which has neither Zotero nor library.json, produces the
same graph as a local render.

Tags come from the Zotero SQLite database rather than library.json, which carries no
tag data (Zotero's CSL JSON export drops them). Reads are read-only and safe while
Zotero is running; when the database is absent — as in CI — tag steps are skipped.
"""

import json
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

LIBRARY_JSON = Path("_bib/library.json")
# Pruned CSL JSON holding only the works the garden actually cites. Unlike
# _bib/library.json (gitignored, local to Paul's Zotero) this file is committed,
# so pandoc can resolve @citekey when the site builds in CI.
CITED_JSON = Path("garden/_cited.json")
NOTES_DIR = Path("garden/notes")
SOURCES_DIR = Path("garden/sources")
# Garden membership beyond citations, kept by Claude during intake. Committed and
# JSON (not YAML) because CI must read it and has no YAML parser.
#   {"last-intake": "YYYY-MM-DD" | null,
#    "items": [{"key": citekey, "added": "YYYY-MM-DD", "related": [citekey, ...]}]}
REGISTRY_JSON = Path("garden/_garden.json")
# Controlled garden tag vocabulary (Phase C). Only these tags drive the "## Tags"
# section and tag edges. {"tags": [{"tag": "kebab-name", "definition": "..."}]}
VOCAB_JSON = Path("garden/_tags.json")
STALE_HOURS = 24

ZOTERO_DIR = Path(os.environ.get("ZOTERO_DATA_DIR") or (Path.home() / "Zotero"))
ZOTERO_SQLITE = ZOTERO_DIR / "zotero.sqlite"

# A tag carries over to a note only if this many of its cited references share it.
# Notes citing a single tagged reference inherit that reference's tags outright.
TAG_MIN_REFS = 2

# Workflow and status tags — about Paul's reading queue, not about the subject.
STATUS_TAGS = {
    "read", "reading", "unread", "to-read", "toread", "to-print", "printed",
    "todo", "done", "wip", "draft", "important", "favorite", "favourite",
    "duplicate", "check", "cited", "skimmed",
}

# JEL classification codes (Q54, F63, …) — useful in Zotero, noise as note tags.
JEL_RE = re.compile(r'^[a-z]\d{1,2}$')

DATE_STEM_RE = re.compile(r'^\d{4}-\d{2}-\d{2}(?:-(\d+))?$')
# @citekey references, ignoring @ inside URLs (e.g. youtube.com/@user).
# Internal : and . are allowed, but a key never ends on punctuation — otherwise
# "@aklin2020: notes that" would capture the key as "aklin2020:". This mirrors
# how pandoc itself delimits citation keys.
CITEKEY_RE = re.compile(r'(?<!/)@(\w[\w-]*(?:[:.][\w-]+)*)')
TAGS_LINE_RE = re.compile(r'^tags:\s*\[([^\]]*)\]', re.MULTILINE)


# ---------------------------------------------------------------------------
# Writing note renaming
# ---------------------------------------------------------------------------

def _parse_fm_date(text):
    m = re.search(r'^date:\s*["\']?(\d{4}-\d{2}-\d{2})["\']?', text, re.MULTILINE)
    return m.group(1) if m else None


def _set_fm_title(text, new_title):
    return re.sub(
        r'^(title:\s*).*$',
        f'\\1"{new_title}"',
        text,
        count=1,
        flags=re.MULTILINE,
    )


def _parse_fm_tags(text):
    m = TAGS_LINE_RE.search(text)
    if not m:
        return []
    return [t.strip() for t in m.group(1).split(",") if t.strip()]


def _set_fm_tags(text, tags):
    line = f"tags: [{', '.join(tags)}]"
    if TAGS_LINE_RE.search(text):
        return TAGS_LINE_RE.sub(lambda _: line, text, count=1)
    # No tags: field yet — insert it just before the frontmatter's closing ---.
    return re.sub(
        r'\A(---\n.*?\n)(---\n)',
        lambda m: m.group(1) + line + "\n" + m.group(2),
        text,
        count=1,
        flags=re.DOTALL,
    )


def rename_writing_notes():
    """Rename notes to YYYY-MM-DD[-N].qmd and sync the title: field.

    Single note on a date  → YYYY-MM-DD.qmd  / title: "YYYY-MM-DD"
    Multiple notes on date → YYYY-MM-DD-1.qmd, YYYY-MM-DD-2.qmd, …
    Notes without a date: field are left untouched.
    Already-dated filenames keep their relative order; new (undated) filenames
    are appended in alphabetical order.
    """
    notes = []
    for path in NOTES_DIR.glob("*.qmd"):
        text = path.read_text(encoding="utf-8")
        date = _parse_fm_date(text)
        if date is None:
            continue
        notes.append((path, date, text))

    by_date = defaultdict(list)
    for path, date, text in notes:
        by_date[date].append((path, text))

    for date, group in by_date.items():
        def sort_key(item):
            path, _ = item
            m = DATE_STEM_RE.match(path.stem)
            if m:
                return (0, int(m.group(1)) if m.group(1) else 1, path.stem)
            return (1, 0, path.stem)

        group.sort(key=sort_key)
        n = len(group)

        for i, (path, text) in enumerate(group):
            new_stem = date if n == 1 else f"{date}-{i + 1}"
            new_path = NOTES_DIR / f"{new_stem}.qmd"
            new_text = _set_fm_title(text, new_stem)

            needs_rename = new_path != path
            needs_title  = new_text != text

            if needs_rename and needs_title:
                new_path.write_text(new_text, encoding="utf-8")
                path.unlink()
                print(f"garden: renamed  {path.name} -> {new_path.name}")
            elif needs_rename:
                path.rename(new_path)
                print(f"garden: renamed  {path.name} -> {new_path.name}")
            elif needs_title:
                path.write_text(new_text, encoding="utf-8")
                print(f"garden: retitled {path.name}")


# ---------------------------------------------------------------------------
# Zotero tags
# ---------------------------------------------------------------------------

def normalize_tag(raw):
    """Fold a Zotero tag to the garden's kebab-case convention.

    Returns None for tags that should not propagate: workflow markers (/unread,
    "To Read"), plugin error tags ("⛔ No DOI found"), and JEL codes.
    """
    t = str(raw).strip()
    # Anything not starting with a word character is a marker, not a subject:
    # "/unread", "⛔ No DOI found", "* starred".
    if not t or not re.match(r'\w', t, re.UNICODE):
        return None
    t = re.sub(r'[\s_/]+', '-', t.lower())
    t = re.sub(r'[^\w-]', '', t, flags=re.UNICODE)
    t = re.sub(r'-{2,}', '-', t).strip('-')
    if not t or t in STATUS_TAGS or JEL_RE.match(t):
        return None
    return t


_ZOTERO_SNAPSHOT = None


def open_zotero_db():
    """Open the Zotero database read-only, including writes still in its WAL.

    Zotero keeps recent writes (e.g. tags just added by /garden) in
    zotero.sqlite-wal until it checkpoints. An immutable read ignores that file,
    and a plain read-only open fails while Zotero holds its lock. So when a
    non-empty WAL exists, the database and its WAL are copied to a temporary
    folder once per run and the copy is opened: SQLite then replays the WAL.
    Zotero's files are never written.
    """
    global _ZOTERO_SNAPSHOT
    wal = ZOTERO_SQLITE.with_name(ZOTERO_SQLITE.name + "-wal")
    if not (wal.exists() and wal.stat().st_size > 0):
        return sqlite3.connect(
            "file:" + ZOTERO_SQLITE.as_posix() + "?mode=ro&immutable=1", uri=True
        )
    if _ZOTERO_SNAPSHOT is None:
        import atexit, shutil, tempfile
        tmp = Path(tempfile.mkdtemp(prefix="garden-zotero-"))
        atexit.register(shutil.rmtree, tmp, ignore_errors=True)
        shutil.copy2(ZOTERO_SQLITE, tmp / "zotero.sqlite")
        shutil.copy2(wal, tmp / "zotero.sqlite-wal")
        _ZOTERO_SNAPSHOT = tmp / "zotero.sqlite"
    return sqlite3.connect(_ZOTERO_SNAPSHOT.as_posix())


def load_zotero_tags():
    """Return {citekey: {tag, ...}} read from the Zotero SQLite database.

    citationKey is a native Zotero field, so this needs no Better BibTeX export.
    Read through open_zotero_db(), which never writes to Zotero's files.
    Returns {} when the database is missing or unreadable.
    """
    if not ZOTERO_SQLITE.exists():
        print(
            f"garden: {ZOTERO_SQLITE} not found — skipping tag inheritance.\n"
            "        Set ZOTERO_DATA_DIR if your Zotero data lives elsewhere."
        )
        return {}

    query = """
        select ck.value, t.name
        from itemData idt
        join itemDataValues ck on ck.valueID = idt.valueID
        join fields f on f.fieldID = idt.fieldID and f.fieldName = 'citationKey'
        join itemTags it on it.itemID = idt.itemID
        join tags t on t.tagID = it.tagID
        where idt.itemID not in (select itemID from deletedItems)
    """
    tags = defaultdict(set)
    try:
        con = open_zotero_db()
        try:
            for citekey, raw in con.execute(query):
                tag = normalize_tag(raw)
                if tag:
                    tags[citekey].add(tag)
        finally:
            con.close()
    except sqlite3.Error as exc:
        print(f"garden: could not read Zotero tags ({exc}) — skipping tag inheritance")
        return {}

    print(f"garden: Zotero tags loaded for {len(tags)} citekeys")
    return dict(tags)


def load_zotero_meta():
    """Return ({citekey: "YYYY-MM-DD" dateAdded}, {citekey: {related citekeys}}).

    Read from the Zotero SQLite database, like tags: library.json carries neither
    the date an item was added nor its Related Items (dc:relation). Relations are
    returned symmetric, since the garden graph is undirected. Returns ({}, {})
    when the database is missing, as in CI.
    """
    if not ZOTERO_SQLITE.exists():
        return {}, {}
    q_items = """
        select i.itemID, i.key, substr(i.dateAdded, 1, 10), ck.value
        from items i
        join itemData idt on idt.itemID = i.itemID
        join fields f on f.fieldID = idt.fieldID and f.fieldName = 'citationKey'
        join itemDataValues ck on ck.valueID = idt.valueID
        where i.itemID not in (select itemID from deletedItems)
    """
    q_rel = """
        select r.itemID, r.object
        from itemRelations r
        join relationPredicates p on p.predicateID = r.predicateID
        where p.predicate = 'dc:relation'
    """
    added, related = {}, defaultdict(set)
    try:
        con = open_zotero_db()
        try:
            id_to_ck, zkey_to_ck = {}, {}
            for item_id, zkey, date_added, citekey in con.execute(q_items):
                id_to_ck[item_id] = citekey
                zkey_to_ck[zkey] = citekey
                added[citekey] = date_added
            for item_id, uri in con.execute(q_rel):
                a = id_to_ck.get(item_id)
                b = zkey_to_ck.get(uri.rstrip("/").split("/")[-1])
                if a and b and a != b:
                    related[a].add(b)
                    related[b].add(a)
        finally:
            con.close()
    except sqlite3.Error as exc:
        print(f"garden: could not read Zotero dates/relations ({exc})")
        return {}, {}
    return added, dict(related)


def load_registry():
    """Return {citekey: {"added": str, "related": [citekey, ...]}} from _garden.json."""
    if not REGISTRY_JSON.exists():
        return {}
    data = json.loads(REGISTRY_JSON.read_text(encoding="utf-8"))
    return {e["key"]: {"added": e.get("added") or "", "related": e.get("related") or []}
            for e in data.get("items", []) if e.get("key")}


def load_vocabulary():
    """Return the set of garden vocabulary tags (empty until Phase C)."""
    if not VOCAB_JSON.exists():
        return set()
    data = json.loads(VOCAB_JSON.read_text(encoding="utf-8"))
    return {t["tag"] for t in data.get("tags", []) if t.get("tag")}


def propagate_tags(zotero_tags):
    """Merge tags from each writing note's cited references into its frontmatter.

    A tag must be shared by TAG_MIN_REFS of the note's cited references to carry
    over, so a note's tags reflect its recurring themes rather than every subject
    touched by every source. Notes citing one tagged reference inherit its tags.

    Existing tags are always preserved — this only ever adds.
    """
    if not zotero_tags:
        return

    touched = 0
    for path in sorted(NOTES_DIR.glob("*.qmd")):
        text = path.read_text(encoding="utf-8")
        cited = {k: zotero_tags[k] for k in set(CITEKEY_RE.findall(text))
                 if k in zotero_tags}
        if not cited:
            continue

        counts = Counter(tag for tags in cited.values() for tag in tags)
        threshold = 1 if len(cited) == 1 else TAG_MIN_REFS
        inherited = sorted(tag for tag, n in counts.items() if n >= threshold)

        existing = _parse_fm_tags(text)
        have = {t.lower() for t in existing}
        added = [t for t in inherited if t not in have]
        if not added:
            continue

        path.write_text(_set_fm_tags(text, existing + added), encoding="utf-8")
        print(f"garden: tagged   {path.name} +{len(added)} ({', '.join(added)})")
        touched += 1

    if touched:
        print(f"garden: {touched} note(s) gained tags from cited references.")


# ---------------------------------------------------------------------------
# Library loading
# ---------------------------------------------------------------------------

def check_library():
    if not LIBRARY_JSON.exists():
        print(
            "garden: _bib/library.json not found — skipping source note generation.\n"
            "        Export Zotero library as Better CSL JSON to _bib/library.json to enable."
        )
        return False
    age = datetime.now() - datetime.fromtimestamp(LIBRARY_JSON.stat().st_mtime)
    if age > timedelta(hours=STALE_HOURS):
        hours = int(age.total_seconds() / 3600)
        print(f"garden: ⚠  library.json is {hours}h old — open Zotero to refresh")
    return True


def load_library():
    """Return (by_key, uri_to_key) where by_key maps citekey -> item dict."""
    with open(LIBRARY_JSON, encoding="utf-8") as f:
        data = json.load(f)
    items = data if isinstance(data, list) else data.get("references", data.get("items", []))
    by_key = {}
    uri_to_key = {}
    for item in items:
        key = item.get("id") or item.get("citekey")
        if not key:
            continue
        by_key[key] = item
        uri = item.get("uri")
        if uri:
            uri_to_key[uri] = key
            # Index by last path segment too (Zotero item key)
            uri_to_key[uri.rstrip("/").split("/")[-1]] = key
    return by_key, uri_to_key


# ---------------------------------------------------------------------------
# Writing note scanning
# ---------------------------------------------------------------------------

def scan_citations():
    """Scan garden/notes/*.qmd for @citekey references.

    Returns dict: citekey -> list of (path, title), deduplicated per note.
    Excludes @ symbols embedded in URLs (e.g. youtube.com/@user).
    """
    result = {}
    for path in sorted(NOTES_DIR.glob("*.qmd")):
        text = path.read_text(encoding="utf-8")
        m = re.search(r'^title:\s*["\']?(.+?)["\']?\s*$', text, re.MULTILINE)
        title = m.group(1).strip("\"'") if m else path.stem
        seen_in_note = set()
        for key in CITEKEY_RE.findall(text):
            if key not in seen_in_note:
                result.setdefault(key, []).append((path, title))
                seen_in_note.add(key)
    return result


# ---------------------------------------------------------------------------
# Metadata helpers
# ---------------------------------------------------------------------------

def fmt_authors(item):
    people = item.get("author") or item.get("editor") or []
    names = [p.get("family", "") for p in people if p.get("family")]
    if not names:
        return "Unknown"
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} & {names[1]}"
    return f"{names[0]} et al."


def fmt_year(item):
    parts = item.get("issued", {}).get("date-parts", [[]])
    return str(parts[0][0]) if parts and parts[0] else ""


def fmt_published(item):
    """Publication date as ISO text at the precision Zotero has: 2017, 2017-03, 2017-03-15."""
    parts = item.get("issued", {}).get("date-parts", [[]])
    if not parts or not parts[0]:
        return ""
    y, *rest = parts[0]
    return "-".join([str(y)] + [f"{int(x):02d}" for x in rest[:2]])


def _initials(given):
    """'Thomas J.' -> 'T. J.', 'Jean-Paul' -> 'J.-P.'."""
    parts = []
    for word in given.replace(".", " ").split():
        parts.append("-".join(f"{w[0]}." for w in word.split("-") if w))
    return " ".join(parts)


def fmt_author_list(item):
    """Short author line for the garden list: "Clark J.", "Schmidt N. & Coelho L.",
    "Schmidt N. et al." Institutions (CSL literal names) are kept whole."""
    people = item.get("author") or item.get("editor") or []
    names = []
    for p in people:
        if p.get("literal"):
            names.append(p["literal"])
        elif p.get("family"):
            ini = _initials(p.get("given") or "")
            names.append(f"{p['family']} {ini}".strip())
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} & {names[1]}"
    return f"{names[0]} et al."


def fmt_url(item):
    if item.get("URL"):
        return item["URL"]
    if item.get("DOI"):
        return f"https://doi.org/{item['DOI']}"
    return ""


def _yaml_str(s):
    """Double-quoted YAML scalar; the generated frontmatter never holds a raw quote."""
    return '"' + str(s).replace("\\", "/").replace('"', "'") + '"'


def parse_frontmatter(text):
    """Minimal reader for the frontmatter this script writes: `key: value` lines,
    quoted strings and `[a, b]` lists. CI has no YAML parser, so links.json is built
    from committed source notes with this instead."""
    m = re.match(r'\A---\n(.*?)\n---\n', text, re.DOTALL)
    if not m:
        return {}
    fm = {}
    for line in m.group(1).splitlines():
        key, sep, val = line.partition(":")
        if not sep or line.startswith((" ", "\t")):
            continue
        val = val.strip()
        if val.startswith("[") and val.endswith("]"):
            fm[key.strip()] = [v.strip().strip("\"'") for v in val[1:-1].split(",") if v.strip()]
        else:
            fm[key.strip()] = val.strip("\"'")
    return fm


def fmt_tags(key, zotero_tags):
    """Tags for a source note, read from the Zotero database.

    library.json is not a tag source: Zotero's CSL JSON export drops tags, so no
    entry carries a keyword field.
    """
    return sorted(zotero_tags.get(key, ()))


def fmt_abstract(item):
    return (item.get("abstract") or "").strip()


# ---------------------------------------------------------------------------
# Cited-works bibliography
# ---------------------------------------------------------------------------

def emit_cited_json(citations, by_key):
    """Write garden/_cited.json — the CSL JSON entries the garden cites.

    _bib/library.json is gitignored, so without this the published site has no
    bibliography and every @citekey renders literally as "[@latour2017]". Writing
    a pruned copy keeps the committed file small and free of uncited material.

    Skipped when the library is unavailable, leaving the committed file intact.
    """
    if not by_key:
        return
    entries = [by_key[k] for k in sorted(citations) if k in by_key]
    if not entries:
        return

    payload = json.dumps(entries, ensure_ascii=False, indent=2) + "\n"
    previous = CITED_JSON.read_text(encoding="utf-8") if CITED_JSON.exists() else None
    if payload != previous:
        CITED_JSON.write_text(payload, encoding="utf-8")
        print(f"garden: _cited.json -> {len(entries)} works")

    missing = sorted(k for k in citations if k not in by_key)
    if missing:
        print(
            f"garden: ⚠  {len(missing)} cited key(s) missing from library.json — "
            f"these render unresolved: {', '.join(missing)}"
        )


# ---------------------------------------------------------------------------
# Network graph data
# ---------------------------------------------------------------------------

def emit_links_json(citations, registry, vocab):
    """Write garden/links.json for the force-directed network visualisation.

    Built from committed files only (notes, source-note frontmatter, the registry,
    the vocabulary), so CI produces the same graph as a local render.

    Nodes: writing notes (type=writing) + garden sources (type=source): every cited
    key plus every registry key that has a source note.
    Edges (all undirected):
      cites    writing note - source note it cites
      shared   writing note - writing note sharing tags or citekeys
      related  source - source linked in Zotero or in the registry
      tag      source - source sharing at least one vocabulary tag
    """
    nodes, edges = [], []

    writing_map = {}  # stem -> {tags: set, citekeys: set}
    for path in sorted(NOTES_DIR.glob("*.qmd")):
        text = path.read_text(encoding="utf-8")
        m = re.search(r'^title:\s*["\']?(.+?)["\']?\s*$', text, re.MULTILINE)
        title = m.group(1).strip("\"'") if m else path.stem
        tags = _parse_fm_tags(text)
        stem = path.stem
        nodes.append({
            "id": stem,
            "type": "writing",
            "title": title,
            "tags": tags,
            "path": f"garden/notes/{stem}.html",
        })
        writing_map[stem] = {"tags": set(tags), "citekeys": set(CITEKEY_RE.findall(text))}

    # Source nodes, read from their notes' frontmatter.
    sources = {}
    for key in sorted(set(citations) | set(registry)):
        f = SOURCES_DIR / f"{key}.qmd"
        fm = parse_frontmatter(f.read_text(encoding="utf-8")) if f.exists() else {}
        if not fm and key not in citations:
            continue  # registry entry whose note was never generated
        sources[key] = fm
        nodes.append({
            "id": key,
            "type": "source",
            "title": (fm.get("title") or key)[:70],
            "tags": sorted(set(fm.get("tags") or []) & vocab),
            "added": fm.get("date-added", ""),
            "path": f"garden/sources/{key}.html",
        })

    for key, citing_notes in citations.items():
        for path, _ in citing_notes:
            edges.append({"source": path.stem, "target": key, "type": "cites"})

    ids = list(writing_map)
    for i, id1 in enumerate(ids):
        for id2 in ids[i + 1:]:
            d1, d2 = writing_map[id1], writing_map[id2]
            if (d1["tags"] & d2["tags"]) or (d1["citekeys"] & d2["citekeys"]):
                edges.append({"source": id1, "target": id2, "type": "shared"})

    # Source - source. A pair linked both ways gets one "related" edge only.
    keys = sorted(sources)
    for i, k1 in enumerate(keys):
        rel1 = set(sources[k1].get("related") or [])
        tags1 = set(sources[k1].get("tags") or []) & vocab
        for k2 in keys[i + 1:]:
            rel2 = set(sources[k2].get("related") or [])
            if k2 in rel1 or k1 in rel2:
                edges.append({"source": k1, "target": k2, "type": "related"})
            elif tags1 & set(sources[k2].get("tags") or []):
                edges.append({"source": k1, "target": k2, "type": "tag"})

    out = NOTES_DIR.parent / "links.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"nodes": nodes, "edges": edges}, f, ensure_ascii=False, indent=2)
    counts = Counter(e["type"] for e in edges)
    print(f"garden: links.json -> {len(nodes)} nodes, {len(edges)} edges "
          f"({', '.join(f'{n} {t}' for t, n in sorted(counts.items()))})")


# ---------------------------------------------------------------------------
# Source note rendering
# ---------------------------------------------------------------------------

def related_lines(related_keys, by_key):
    if not related_keys:
        return ["<!-- none yet -->"]
    lines = []
    for key in related_keys:
        ritem = by_key[key]
        label = fmt_authors(ritem)
        year = fmt_year(ritem)
        if year:
            label = f"{label} ({year})"
        lines.append(f"- [{label}]({key}.qmd)")
    return lines


def cited_lines(citing_notes):
    if not citing_notes:
        return ["<!-- none yet -->"]
    return [f"- [{title}](../notes/{path.name})" for path, title in citing_notes]


def tag_lines(garden_tags):
    """Each tag links to the garden list filtered to that tag (garden.html#tag=…)."""
    if not garden_tags:
        return ["<!-- none yet -->"]
    return [" ".join(f"[{t}](../../garden.html#tag={t}){{.tag}}" for t in garden_tags)]


def build_source_note(key, item, related_keys, by_key, citing_notes, zotero_tags,
                      vocab, date_added):
    """Render a source note. Regenerated whole on every local render, so it is
    never hand-edited; CI has no library and leaves the committed notes as they are.

    `author:` stays out of the frontmatter (the journal theme would print it twice);
    the list under the graph reads `authors:` instead.
    """
    tags = fmt_tags(key, zotero_tags)
    garden_tags = sorted(set(tags) & vocab)
    abstract = fmt_abstract(item)

    publisher = (item.get("publisher") or item.get("institution") or
                 item.get("container-title") or "")
    year      = fmt_year(item)
    isbn      = item.get("ISBN", "")
    doi       = item.get("DOI", "")
    url       = fmt_url(item)
    published = fmt_published(item)
    authors   = fmt_author_list(item)
    author    = fmt_authors(item)

    fm = [
        "---",
        "type: source",
        f"title: {_yaml_str(item.get('title', 'Untitled'))}",
        f"zotero-key: {key}",
        f"tags: [{', '.join(tags)}]",
        f"related: [{', '.join(related_keys)}]",
        f"garden-tags: [{', '.join(garden_tags)}]",
    ]
    if authors:    fm.append(f"authors: {_yaml_str(authors)}")
    if published:  fm.append(f"published: {_yaml_str(published)}")
    if date_added: fm.append(f"date-added: {_yaml_str(date_added)}")
    if url:        fm.append(f"url: {_yaml_str(url)}")
    if publisher:  fm.append(f"publisher: {_yaml_str(publisher)}")
    if year:       fm.append(f"year: {year}")
    if isbn:       fm.append(f"isbn: {_yaml_str(isbn)}")
    if doi:        fm.append(f"doi: {_yaml_str(doi)}")
    fm.append("---")

    meta_fields = []
    if author and author != "Unknown":
        meta_fields.append(f"**Author:** {author}")
    if publisher:
        meta_fields.append(f"**Publisher:** {publisher}")
    if year:
        meta_fields.append(f"**Date:** {year}")
    if isbn:
        meta_fields.append(f"**ISBN:** {isbn}")
    # DOI and web link are not repeated here: the title block shows a DOI column, or a
    # Source column (garden/sources/_partials/title-metadata.html) when there is no DOI.

    meta_block     = "  \n".join(meta_fields) + "\n\n" if meta_fields else ""
    abstract_block = f"**Abstract:** {abstract}\n\n" if abstract else ""

    return (
        "\n".join(fm) + "\n\n"
        f"{meta_block}"
        f"{abstract_block}"
        f"## Tags\n\n" + "\n".join(tag_lines(garden_tags)) + "\n\n"
        f"## Related to\n\n" + "\n".join(related_lines(related_keys, by_key)) + "\n\n"
        f"## Cited in\n\n" + "\n".join(cited_lines(citing_notes)) + "\n"
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    # Step 1: Rename notes (no library needed).
    if NOTES_DIR.exists():
        rename_writing_notes()

    if not NOTES_DIR.exists():
        return

    SOURCES_DIR.mkdir(parents=True, exist_ok=True)

    # Step 2: Scan citations; read the registry and vocabulary (all committed).
    citations = scan_citations()
    registry = load_registry()
    vocab = load_vocabulary()

    # Step 3: Inherit tags from cited references (needs Zotero, not library.json).
    zotero_tags = load_zotero_tags()
    propagate_tags(zotero_tags)
    date_added, zotero_related = load_zotero_meta()

    # Step 4: Source notes for every garden key: cited, or promoted via the registry.
    # Needs the library; in CI the committed notes are used as they are.
    has_library = check_library()
    by_key, _ = load_library() if has_library else ({}, {})

    if has_library:
        garden_keys = set(citations) | set(registry)
        # Registry links are symmetric, like Zotero's own Related Items.
        reg_related = defaultdict(set)
        for k, entry in registry.items():
            for r in entry["related"]:
                reg_related[k].add(r)
                reg_related[r].add(k)

        created = updated = skipped = 0
        for key in sorted(garden_keys):
            if key not in by_key:
                print(f"garden: @{key} not found in library.json — skipping")
                skipped += 1
                continue
            related = sorted(
                k for k in (zotero_related.get(key, set()) | reg_related[key])
                if k in garden_keys and k in by_key and k != key
            )
            added = date_added.get(key) or registry.get(key, {}).get("added", "")
            text = build_source_note(key, by_key[key], related, by_key,
                                     citations.get(key, []), zotero_tags, vocab, added)
            dest = SOURCES_DIR / f"{key}.qmd"
            old = dest.read_text(encoding="utf-8") if dest.exists() else None
            if text != old:
                dest.write_text(text, encoding="utf-8")
                print(f"garden: {'updated ' if old else 'created '} {dest.name}")
                updated += bool(old)
                created += not old
        if created or updated or skipped:
            print(f"garden: {created} created, {updated} updated, {skipped} skipped.")

        orphans = sorted(p.stem for p in SOURCES_DIR.glob("*.qmd") if p.stem not in garden_keys)
        if orphans:
            print(f"garden: ⚠  {len(orphans)} source note(s) neither cited nor in "
                  f"_garden.json, left out of the graph: {', '.join(orphans)}")

    # Step 5: links.json from committed files + the bibliography of cited works.
    emit_links_json(citations, registry, vocab)
    emit_cited_json(citations, by_key)


if __name__ == "__main__":
    main()
