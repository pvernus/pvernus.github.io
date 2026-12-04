# Memory — Personal Academic Website

## [LEARN:zotero] The library export is Better CSL JSON, a plain list

The Better BibTeX automatic export the garden reads is **Better CSL JSON** (not "Better
BibTeX JSON", whose structure the hook cannot read). It is a top-level JSON array, not a
dict. Always guard with `isinstance(data, list)` before calling `.get()`.

## [LEARN:garden] Pre-render pipeline order matters

`_pre-render.py` renames writing notes before scanning citations, so source notes point at
the final date-based filenames. In CI (no `_bib/`, no Zotero) source notes are not
regenerated: the committed `garden/sources/*.qmd` are exactly what ships.

## [LEARN:quarto] Without an explicit `render:` list, Quarto publishes every `.md`

With no `project.render` key Quarto renders every `.qmd` *and* `.md` — `CLAUDE.md` and
`MEMORY.md` become live pages. Declare `render: ["**/*.qmd"]`; any `.md` that should
publish must then be listed by name.

## [LEARN:seo] `robots.txt` Disallow prevents de-indexing, it doesn't cause it

`Disallow` controls *crawling*, not *indexing*. Adding it for an already-indexed
page stops the crawler from refetching, so it never observes the 404 — the stale
entry persists, often shown as a bare URL with "No information is available."
A disallowed URL can also be indexed from inbound links alone, never having been read.

**To remove an indexed page:** leave it crawlable and let it 404/410, or serve
`noindex`. The removal signal has to be *visible* to the crawler.

## [LEARN:git] `git status` can hide working-tree edits (racy-timestamp stat cache)

Git skips content comparison when a file's mtime matches its index entry, so a
real edit can stay invisible until an unrelated command re-stats the file. A
`garden.qmd` prose change surfaced only after a script touched the directory.

Before concluding a tree is clean — especially prior to a selective commit — run
`git diff` rather than trusting `git status` alone.

## [LEARN:skill-design] Tier thresholds must be derived from the achievable population

A skill that gates progress on a counter needs its tiers checked against how many
items can actually reach the counter. The `/voice` skill promotes rules from
`[provisional]` after 3 confirmations, then sets maturity tiers at `<15` /
`15–49` / `≥50` *promoted rules* — but its profile holds 5 rules, and the
confirmation loop only promotes existing rules, never creates them. The second
tier is unreachable by design, so the label reads `bootstrap` forever.

**The trap:** the counter and the thresholds were specified independently. The
counter is over a population one operation grows (`rule-add`) and another merely
transforms (`rule-confirm`) — but the user's routine loop only ever runs the
second.

**When writing any gate:** ask what the ceiling is if every pending item passes.
If that ceiling sits below the next threshold, either the threshold is wrong or
the loop is missing a way to grow the population. Applies to quality gates,
maturity levels, and confidence counters alike — a progress signal that cannot
advance is worse than none, because it reads as failure rather than as
mis-specification.

## [LEARN:zotero] Zotero's CSL JSON export drops tags — the database is the only source

A pipeline reading `keyword` from the CSL JSON export found it on 0 of 9,327 items; the
code looked correct and had never worked. Tags live in `zotero.sqlite`, joined on the native
`citationKey` field (query in `_pre-render.py`, `load_zotero_tags()`).

**Lessons:** when a feature "has never worked", count its *input* across the whole dataset
before debugging the logic. Raw tag vocabularies are dirty — require a tag on ≥2 sources
before it carries over, and normalise case and spacing.

## [LEARN:ci] A gitignored input silently breaks the *published* build only

`_bib/library.json` is gitignored, so pages rendered fine locally and published with literal
`[@latour2017]`; pandoc only warns, CI stays green. Fix: commit a pruned derivative
(`garden/_cited.json`), set `bibliography` once at project level (a per-document field
overrides it with a path CI lacks), and commit the derivative together with the notes that
need it. Generalises to any gitignored build input: if the build "works", it works only for
you.

## [LEARN:d3] `forceCenter` does not hold disconnected components together

`forceCenter` only translates the centroid; `forceManyBody` repels at unbounded range, so
disconnected clusters drift out of the viewport silently. Combine
`forceManyBody().distanceMax(300)`, weak `forceX`/`forceY`, and a clamp in the tick handler.
`d3-force` runs under Node, so convergence can be asserted headlessly.

## [LEARN:data] An empty result from one access path is not absence of data

Ran an extraction that concluded a source library's entire French half was
unannotated, and filed 14 sources as "nothing to learn". The highlights existed.
They lived in a **second storage location** the query never touched — and a third
existed too. The first pass captured 32% of the available signal and reported the
other 68% as absent.

The failure is silent by construction: an empty result and a genuinely empty
store are indistinguishable from the call site. Nothing errors.

Before concluding data does not exist:
- **Enumerate storage locations, not queries.** The same logical record often has
  several representations — a structured table, an embedded markup span, a
  plain-text export — written by different tools at different times.
- **Distrust a clean negative that fits a story.** "The FR half is unannotated"
  had a plausible explanation ready (read in print, not on screen), which is
  exactly why it survived unchallenged.
- **Check the API's own scope.** The library call read annotations on an item's
  *primary* attachment only; items with a second attachment silently lost theirs.

State the base a statistic was computed over, every time. "32% carry a named
actor" and "32% of the third of the data I could see" are different claims.

## [LEARN:security] Assert a generated file's write path against gitignore

Wrote a tool that extracted quoted passages from copyrighted sources. The skill
governing it stated plainly that this text must never reach a commit. The tool
defaulted to writing its output *next to itself* — inside the repo, in a tracked
directory. The invariant and its violation shipped in the same change.

Caught incidentally, by reading `git status` during unrelated session capture.

For any tool emitting a derivative of sensitive input:
- Pin the output directory explicitly and comment *why* it must stay there.
- Verify with `git check-ignore -v <path>` — it prints the matching rule, so a
  pass is evidence rather than an absence of failure.
- Treat `os.path.dirname(__file__)` as a smell for output. It is convenient for
  a script living in a scratch dir and wrong for one living in the repo.

The general shape: a rule written in prose in one file cannot enforce anything
about code in another. If an invariant matters, something must assert it.

## [LEARN:zotero] MCP tag selection also hits automatic tags — select by item key

`zotero_batch_update(tag="Africa", add_tags=["africa"], remove_tags=["Africa"])` selected
113 items, not the 11 manually tagged ones: the selector matches the tag *name*, including
items where "Africa" is an **automatic** (publisher-keyword) tag. Every tag added through the
MCP is manual, so the call silently turned 102 publisher keywords into manual tags.

- For any bulk tag change, compute the item keys in SQLite with `itemTags.type = 0`
  (manual) and pass `item_keys=[...]`. Never select by tag name.
- Automatic tags cannot be renamed through the MCP without becoming manual. Leave them, or
  hide them in Zotero (tag selector → untick *Display Automatic*).
- A "0 items added" line next to "N removed" usually means the item already had the target
  spelling — verify, don't assume loss.

## [LEARN:zotero] Bulk MCP writes can report success and skip items — verify in SQLite

Removing `zotmoov` from 1,365 attachments: each pass reported "removed: N items" but also
"Items skipped", and 462 attachments kept the tag through repeated passes (0 updated on the
last). Retrying does not help. Zotero's own tag selector → Delete Tag (from My Library, with
*Display All Tags in This Library* on) cleared them. After any bulk write, recount in SQLite
before reporting done.

## [LEARN:quarto] Override a title-block partial for one directory only

Quarto's title block shows only standard fields (author, date, `doi`…); other frontmatter
(`publisher:`, `url:`) is not displayed unless repeated in the body. To add a field,
copy the default partial from `<quarto>/share/formats/html/templates/title-metadata.html`
into the directory (e.g. `garden/sources/_partials/`), add the branch, and wire it with a
`_metadata.yml` holding `template-partials: [_partials/title-metadata.html]`. Underscore
paths are not rendered. Pin the copy to the Quarto version in a comment — a Quarto
upgrade can change the default.

## [LEARN:js] `history.replaceState` fires no `hashchange`

Several listeners keyed on `#tag=` (list filter, graph fading) all reset on `hashchange`, but
clearing the hash with `replaceState` notifies none of them. Dispatch
`window.dispatchEvent(new HashChangeEvent("hashchange"))` after it so every listener resets.
