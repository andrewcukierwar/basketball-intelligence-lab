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

The maintainer reviews it on port 5173. The name is "Basketball Intelligence Learning Lab" or "BILL" everywhere, by their decision.

## Second round: a modern front page

After feedback that the first version still felt dated, the front page was rebuilt. It replaces the parts above that it contradicts: Source Sans 3 and Source Serif 4 are gone, and so is the drawn portrait.

- **Stories.** `stories.js` picks the lead and three smaller stories from the edition. A new best player leads; otherwise the best player and the largest surprise take turns by date. A surprise needs a gain larger than its 95% range. Every headline has a tested condition, and none uses a pronoun.
- **Emblems.** `emblem.js` draws up to eight skill percentiles as petals of dots, with the team's color in the middle. A player without skills gets a plain disc and a note.
- **Motion.** Dots rise from the projection to today's rating, then glide on a filter. One orange mark travels between players. All of it is off under `prefers-reduced-motion`.
- **Type.** Libre Franklin for numbers and labels, Newsreader for text and headlines. A switch to Fraunces headlines shows only on the development server (`faces.jsx`); remove it once the maintainer has chosen.
- The test that wanted table rows above the fold now wants the lead, chart and player there, because three stories stand between them and the table.
- Found on the way: a card saved while the names faded in had faint names. Fixed in `card.jsx`, with a test.
- Open: the maintainer's choice of font, then the same layout ideas for the other pages, which so far only have the new type and lines. Independent review has not happened.
