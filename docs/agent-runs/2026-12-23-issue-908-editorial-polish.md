# Issue #908: editorial polish before launch

- **Issue / branch:** #908, `claude/issue-908-polish`
- **Evidence class:** none; only looks and layout change. No model, data or API change.

## Done

- One horizontal masthead over a double rule, and a page 1,180 px wide.
- Inputs and selects have stone borders, 4 px corners, a drawn chevron and a visible focus ring on every page. Buttons use the site's font.
- Front page: landscape chart with half-transparent dots, an orange halo on the chosen player, and names on the best two ratings and the largest surprise each way. The spotlight sits beside a hairline and leads with the gap to the projection.
- Fantasy openings are small tables. Teams with someone out but no clear gain fold into one line.
- Explore and the style map use blue, orange and slate; other groups are warm gray.
- `web/labels.js` places names on both charts so that they stay in the plot, never cover each other, and cover as few dots as they can. A name without room is left out.

## Tradeoffs

- The orange gap text (#F58426 on ivory) was asked for. Its contrast is about 2.4 to 1, under the usual 3 to 1 for large text. Both numbers it is made of stand below it in ink.
- The openings table leaves out how much of the points come from a bigger role. The columns still include it, as the note under the tables says. Total minutes show on hover.

## Verification

- Every page at 390 and 1440 px: no sideways scrolling and no console errors, on invented data in the tests and on a copy of the live data.
- At 1440 by 900 the front page shows masthead, headline, chart, spotlight and the first two table rows.
