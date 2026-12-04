---
name: garden
description: Garden intake — review items recently saved to Zotero, promote the ones Paul picks into the garden with vocabulary tags and related-item links, write the tags to Zotero, regenerate and publish. Use when Paul runs /garden or asks to add Zotero items to the garden graph.
argument-hint: "[since YYYY-MM-DD]"
allowed-tools: ["Read", "Write", "Edit", "Bash", "Glob", "Grep", "AskUserQuestion", "ToolSearch"]
---

# /garden — Garden intake

*v1.0 — Promote recently saved Zotero items into the garden graph*

Purpose: Paul empties browser tabs into Zotero; this run decides which of those items
enter the garden, tags them from the vocabulary and links them to existing items.

## Input
$ARGUMENTS — optional `since YYYY-MM-DD`; default is `last-intake` in `garden/_garden.json`.

## Files

| File | Role |
|------|------|
| `garden/_garden.json` | Registry of promoted items (`key`, `added`, `related`) + `last-intake` |
| `garden/_tags.json` | The tag vocabulary. Only these tags count in the garden |
| `.claude/skills/garden/recent_items.py` | Read-only list of new Zotero items not yet in the garden |
| `.claude/skills/garden/registry.py` | Safe edits to `_garden.json` (`add`, `relate`, `last-intake`, `show`) |

Run both scripts from the repo root.

## Rules that hold throughout

- **Zotero writes happen only through the Zotero MCP, only inside this run, and only after
  Paul has granted access in step 6.** Never fall back to `zotero-cli` for writes.
- **Write access is revoked at the end of every run (step 9), whatever happened.** Paul's
  default is a read-only Zotero.
- **Nothing is promoted, tagged or linked without Paul's explicit pick.** Suggest, then wait.
- Tags come from `garden/_tags.json`. A tag outside it is a *proposal*: say so, and add it to
  the vocabulary only if Paul approves it by name.
- Only **add** tags in Zotero, never remove or rename. Library-wide cleanup is Phase E.

## Steps

### 1. Gate: Zotero MCP connected

1. `ToolSearch` for `zotero`. If no `mcp__zotero__*` tools exist, **stop**:
   "The Zotero MCP is not connected — /garden needs it. Nothing was changed."
2. Do **not** ask for write access yet. It is requested in step 6, right before the writes,
   so the write window stays as short as possible.

### 2. List what is new

`python .claude/skills/garden/recent_items.py [--since DATE]`

- The script reads a copy of the database plus its WAL, so items saved minutes ago appear.
- **Citekeys: trust `_bib/library.json` over the SQLite value.** When Paul has just fixed
  citekeys, the export reflects them before the list does. Match each item by title in
  `library.json` and use that `id`. A key containing `/`, `&`, a space, or starting with
  `zotero-item-` or a digit cannot be promoted (it breaks file paths or URLs): list these
  separately and ask Paul to fix them in Zotero (Better BibTeX → Refresh citation key).
- Show a compact numbered table: `# | title (≤70 chars) | type | added | domain of url`.
  Mark items with no citekey as *cannot promote* (no citekey = no source note).
- At ~120 items/month a fortnight is ~50 rows; if more than 60, say so and offer `--since`.

### 3. Paul picks

Ask which numbers to promote (free text is fine: "3, 7, 12-15"). Items not picked stay in
Zotero untouched and will not be shown again after `last-intake` moves forward. Say this.

### 4. Tags and links, per picked item

For each pick, read its metadata (`zotero_get_item_metadata`, abstract on) and propose:

- **1–3 vocabulary tags** with a one-line reason each. Reuse existing tags before proposing
  new ones; mark any new tag `NEW — needs your approval`.
- **Related garden items**, if any obvious ones exist (same author, direct reply, same event).
  Show garden items as `Author (year)`. Paul may name others.

Present all picks in one table: `item | proposed tags | proposed links`. Wait for Paul to
confirm or edit. Apply his edits literally.

### 5. Vocabulary changes (only if Paul approved a new tag)

Add `{"tag": ..., "definition": ...}` to `garden/_tags.json` (kebab-case, one-line definition
Paul agreed to). Keep the file's order: append at the end of the matching group.

### 6. Write tags to Zotero

First ask for access: tell Paul *"Switch to Zotero and click **Always Allow**. A plain Allow
covers only one write, and this run makes one write per tag. I revoke it right after."*, then
call `zotero_authorize_local_writes(app_name="Claude Code — /garden", timeout=55)`. If it is
refused or times out, skip the Zotero writes (do not retry more than once: Zotero rate-limits),
say so, and continue with step 7; the site tags will then be missing until a later run.

Group the confirmed tags by tag and call `zotero_batch_update(item_keys=[...], add_tags=[tag])`
once per tag, in parallel. Use the `zkey` values from step 2, not citekeys.
Verify: `processed` should equal the number of keys. If an item reports *not found*, check it
with `zotero_get_item_metadata` and report it rather than retrying blindly.

### 7. Register and regenerate

1. For each pick: `python .claude/skills/garden/registry.py add KEY --added YYYY-MM-DD --related a,b`
   (`--added` = the item's Zotero date added from step 2).
2. `python .claude/skills/garden/registry.py last-intake <today>`
3. `python _pre-render.py` — expect `N created`. Each new item must now have
   `garden/sources/KEY.qmd` with its tags in `## Tags`. A pick reported as *not found in
   library.json* means the Better CSL JSON auto-export is stale: ask Paul to check that
   Zotero is open with "Keep updated" on, then re-run this step.
4. Report the new graph size from the `links.json ->` line.

### 8. Publish (only when Paul says so)

Stage by path only: `garden/_garden.json`, `garden/_tags.json` (if changed),
the new `garden/sources/*.qmd`, `garden/links.json`, and any tracked source notes whose
`## Related to` gained a link. If unpublished drafts exist in `garden/notes/`, use the
hold-aside procedure in `.claude/state/personal-memory.md` (move draft out → run
`_pre-render.py` → assert the draft's date appears 0 times in `links.json` and
`_cited.json` → stage → commit → push → move draft back → re-run `_pre-render.py`).
Commit message: `Plant N items in the garden` plus the titles, imperative mood.

### 9. Revoke write access (always; do it right after step 6's writes)

1. `zotero-mcp authorize-local --revoke` (removes the stored key).
2. Tell Paul to finish in Zotero: **Settings → Advanced → Clear Write Authorizations**.
   The running session keeps the key in memory until then.
3. Confirm nothing is stored: `~/.config/zotero-mcp/config.json` has no key field.

## Output

End with a short report: items promoted (title → tags → links), new vocabulary tags (if
any), Zotero writes done or skipped, files committed or left local, and the reminder to clear
write authorizations in Zotero.
