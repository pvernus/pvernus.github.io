#!/usr/bin/env python3
"""List Zotero items added since the last garden intake (read-only).

Used by /garden. Reads ~/Zotero/zotero.sqlite (override with ZOTERO_DATA_DIR)
without writing to it, the same way _pre-render.py reads tags.

Prints a JSON array, newest first, of items that are NOT already in the garden
(cited by a writing note or listed in garden/_garden.json):
  {citekey, zkey, type, added, title, url, tags}

Usage (from the repo root):
  python .claude/skills/garden/recent_items.py                 # since last-intake
  python .claude/skills/garden/recent_items.py --since 2026-11-01
  python .claude/skills/garden/recent_items.py --limit 40

Without a last-intake date and without --since, the last 14 days are shown.
"""

import argparse
import json
import os
import re
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ZOTERO_SQLITE = Path(os.environ.get("ZOTERO_DATA_DIR") or (Path.home() / "Zotero")) / "zotero.sqlite"
REGISTRY_JSON = Path("garden/_garden.json")
NOTES_DIR = Path("garden/notes")
CITEKEY_RE = re.compile(r'(?<!/)@(\w[\w-]*(?:[:.][\w-]+)*)')
SKIP_TYPES = ("attachment", "note", "annotation")


def connect():
    """Open read-only, including recent writes still in Zotero's WAL.

    When a non-empty zotero.sqlite-wal exists, the database and its WAL are copied
    to a temporary folder and the copy is opened, so SQLite replays the WAL.
    Zotero's own files are never written. Returns (connection, stale=False).
    """
    import atexit, shutil, tempfile
    wal = ZOTERO_SQLITE.with_name(ZOTERO_SQLITE.name + "-wal")
    if not (wal.exists() and wal.stat().st_size > 0):
        return sqlite3.connect("file:" + ZOTERO_SQLITE.as_posix() + "?mode=ro&immutable=1", uri=True), False
    tmp = Path(tempfile.mkdtemp(prefix="garden-intake-"))
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)
    shutil.copy2(ZOTERO_SQLITE, tmp / "zotero.sqlite")
    shutil.copy2(wal, tmp / "zotero.sqlite-wal")
    return sqlite3.connect((tmp / "zotero.sqlite").as_posix()), False


def garden_keys():
    keys = set()
    for p in NOTES_DIR.glob("*.qmd"):
        keys |= set(CITEKEY_RE.findall(p.read_text(encoding="utf-8")))
    last = None
    if REGISTRY_JSON.exists():
        reg = json.loads(REGISTRY_JSON.read_text(encoding="utf-8"))
        keys |= {e["key"] for e in reg.get("items", []) if e.get("key")}
        last = reg.get("last-intake")
    return keys, last


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", help="YYYY-MM-DD; default: last-intake in _garden.json")
    ap.add_argument("--limit", type=int, default=60)
    args = ap.parse_args()

    if not ZOTERO_SQLITE.exists():
        sys.exit(f"{ZOTERO_SQLITE} not found. Set ZOTERO_DATA_DIR.")

    in_garden, last = garden_keys()
    since = args.since or last or (date.today() - timedelta(days=14)).isoformat()

    con, stale = connect()
    field = lambda name: f"""
        (select v.value from itemData d
           join fields f on f.fieldID = d.fieldID and f.fieldName = '{name}'
           join itemDataValues v on v.valueID = d.valueID
         where d.itemID = i.itemID)"""
    q = f"""
        select {field('citationKey')}, i.key, t.typeName, i.dateAdded,
               {field('title')}, {field('url')}, i.itemID
        from items i join itemTypes t on t.itemTypeID = i.itemTypeID
        where t.typeName not in {SKIP_TYPES}
          and i.itemID not in (select itemID from deletedItems)
          and i.libraryID = 1
          and substr(i.dateAdded, 1, 10) >= ?
        order by i.dateAdded desc
    """
    out = []
    for citekey, zkey, typ, added, title, url, item_id in con.execute(q, (since,)):
        if citekey and citekey in in_garden:
            continue
        tags = [r[0] for r in con.execute(
            "select t.name from itemTags it join tags t using(tagID) "
            "where it.itemID = ? and it.type = 0", (item_id,))]
        out.append({"citekey": citekey or "", "zkey": zkey, "type": typ,
                    "added": added[:10], "title": title or "", "url": url or "",
                    "tags": tags})
        if len(out) >= args.limit:
            break
    con.close()

    print(json.dumps({"since": since, "stale_read": stale, "count": len(out),
                      "items": out}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
