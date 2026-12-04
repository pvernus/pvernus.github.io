#!/usr/bin/env python3
"""Edit garden/_garden.json, the list of items promoted into the garden. Used by /garden.

  python .claude/skills/garden/registry.py add KEY --added YYYY-MM-DD [--related a,b]
  python .claude/skills/garden/registry.py relate KEY --related a,b
  python .claude/skills/garden/registry.py last-intake YYYY-MM-DD
  python .claude/skills/garden/registry.py show

Links are stored once and made symmetric by _pre-render.py, so `relate A --related B`
is enough for both notes to list each other.
"""

import argparse
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
REGISTRY_JSON = Path("garden/_garden.json")


def load():
    if REGISTRY_JSON.exists():
        return json.loads(REGISTRY_JSON.read_text(encoding="utf-8"))
    return {"last-intake": None, "items": []}


def save(reg):
    reg["items"].sort(key=lambda e: (e.get("added") or "", e["key"]))
    REGISTRY_JSON.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8", newline="\n")


def split(s):
    return [x.strip() for x in (s or "").split(",") if x.strip()]


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add"); a.add_argument("key"); a.add_argument("--added", required=True)
    a.add_argument("--related", default="")
    r = sub.add_parser("relate"); r.add_argument("key"); r.add_argument("--related", required=True)
    l = sub.add_parser("last-intake"); l.add_argument("date")
    sub.add_parser("show")
    args = ap.parse_args()

    reg = load()
    by_key = {e["key"]: e for e in reg["items"]}

    if args.cmd == "add":
        e = by_key.get(args.key)
        if e:
            print(f"{args.key} already registered; merging related links")
        else:
            e = {"key": args.key, "added": args.added, "related": []}
            reg["items"].append(e)
        e["related"] = sorted(set(e["related"]) | set(split(args.related)) - {args.key})
    elif args.cmd == "relate":
        e = by_key.get(args.key)
        if not e:
            sys.exit(f"{args.key} is not in the registry (cited-only items: add it first)")
        e["related"] = sorted(set(e["related"]) | set(split(args.related)) - {args.key})
    elif args.cmd == "last-intake":
        reg["last-intake"] = args.date
    elif args.cmd == "show":
        print(json.dumps(reg, ensure_ascii=False, indent=2))
        return

    save(reg)
    print(f"garden/_garden.json: {len(reg['items'])} items, last-intake {reg['last-intake']}")


if __name__ == "__main__":
    main()
