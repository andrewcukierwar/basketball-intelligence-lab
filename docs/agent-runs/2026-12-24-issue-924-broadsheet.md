# Agent run: redesign the site after the broadsheet mockup

- **Date:** 2026-12-24
- **Status:** Awaiting the maintainer's review
- **Related issues:** #924
- **Branch:** `claude/issue-924-broadsheet`

## Work completed

- The front page follows the mockup: large headline, chart with axis lines and leader lines, spotlight with a drawn portrait, and a ruled table with its filters in the heading.
- Type, colors, rules and tables changed on every page. Source Sans 3 replaces Inter, and Source Serif 4 uses its display cut.
- New: a finder in the masthead, and a position filter.
- The ratings table no longer shows type and minutes. The type is in the spotlight, and both are on the profile and in Explore.

## Differences from the mockup

- The portrait is a drawing. There is no licensed source of player photos.
- The axis says "Starting projection", because some players' projections are from after opening night.
- There is a minutes filter instead of a season menu: the site has one season.

## Verification performed

79 page tests, 22 server tests, prettier and mypy pass. Every page was looked at on real data at 1536 and 390 pixels.

## Next actions

The maintainer reviews it on port 5173. Citations and `llms.md` still say "Basketball Intelligence Learning Lab"; the masthead says "Basketball Intelligence Lab".
