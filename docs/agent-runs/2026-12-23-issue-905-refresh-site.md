# Issue #905: the site did not follow a pre-game refresh

- **Issue / branch:** #905, `claude/refresh-site`
- **Evidence class:** none; no model, forecast or rating changes.

## What was wrong

The first live refresh (2026-12-23, 12:15 ET) published its export, and the site build then stopped:
`the export lists no attribution step`. A refresh lists only the four steps of its night that it
reads itself (season, ratings, prepare, impact). The site also reads attribution, outlook, playout
and replays, which only a nightly build makes. The site tests had covered nightly exports only.

## The fix

`bil.site.source` now takes the night's receipts from the night's own export. It checks that export
against the hash in the night's `done.json`, and refuses a night whose receipts differ from the ones
the refresh names. The runner is unchanged, so refreshes published before the fix can be shown too.

## Also fixed

"14 days ago" matched no rating when that day had no games (December 9, for the edition of the 23rd),
so the movers list and the 14-day column on the explore page were empty. Both now use the next game day.
Its ratings are also from before that day's games, and no game that the model uses was played in between.

## Verification

- `tests/test_site.py`: a refresh builds, with its own forecasts and the night's other files. Five
  changed or unfinished nights are refused.
- The real export that failed (`20261223T170806Z-refresh`) builds in 6 seconds.

## Next

Reinstall the nightly runner at the new `main`, which also brings pages #888 to #895 to the nightly
site.
