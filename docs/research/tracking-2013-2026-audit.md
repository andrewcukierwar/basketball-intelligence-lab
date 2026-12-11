# Lagged tracking and Draft Combine backfill (#487)

Historical results from the original run. See the [December audit and corrected results](m12-data-remediation.md) for the current evidence and artifact paths.

The verified GitHub backfill covers 13 seasons of 10 SportsDataverse
tracking families and four supplemental player tables through 2025–26,
plus 11 seasons of regular and playoff hustle. The snapshot includes
the 2012–13 catch-and-shoot and pull-up inventory for the coverage
check. NBA.com supplies the underlying data, which remains in the
private local research store. [LeagueDash release](https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/nba_stats_leaguedash)
[Hustle release](https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/nba_stats_hustle)

## Source and timing

`bil.data.m12_backfill` verifies each download against the publisher's
asset SHA-256 and byte size, scans Parquet data pages, and records release
ID, publisher timestamp, rows and columns. There are 202 pinned LeagueDash
assets including standings, 22 hustle assets, and 27 combine assets.
The saved November inventory's 2026–27 standings file changed upstream
and failed digest verification. The backfill records the gap. Weekly
prospective capture is tracked under #483.

`bil.features.lagged_tracking` admits one regular-season totals row per
player and family under `source_season < target_season`. It rejects
same-season totals and duplicate player totals. The historical inputs are
retrospective. Season ordering prevents same-season leakage, while the
publisher's later rebuild dates cannot establish historical capture times.
The derived manifest binds Parquets, raw receipts and official IDs.

Exact NBA IDs link 1,290 combine player-year rows. Another 583 rows are
quarantined for missing linkage or duplicated player-year keys. Barefoot
height, wingspan and standing reach are inches, weight is pounds, hand
size is inches, and agility and sprints are seconds. Ape index is
wingspan minus measured barefoot height. Direct combine heights need no
adjustment. Pre-2019 roster heights receive the requested −0.575 inch
offset. Missing or conflicting roster height can use an exact-ID
combine measurement with a known date strictly before the origin.
Across 7,048 prior-season roster and box identity combinations, 849 lacked
a roster height. Exact combine links filled 427 of those and 422 stayed
missing. Audit dates follow the existing draft-year rule, including its pandemic
exceptions. These are historical availability rules for retrospective
research. [Combine release](https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/nba_stats_draft_combine)

## Era boundary

All 678 rows in each 2012–13 catch-and-shoot and pull-up file have zero
attempts. Positive-minute players therefore still lack conversion data.
The delivered 2013–14 to 2025–26 adapters omit those placeholder inputs.

The boundary census compares regular-season totals for positive-minute players.
Means and sample SDs are unweighted across players. The private audit covers
all 13 seasons and separates mode, season type, rows, distinct IDs, missing or
zero minutes, and metric-level support.

| Per-36 feature | 2016–17 mean (SD) | 2017–18 mean (SD) |
| --- | ---: | ---: |
| Drives | 5.12 (4.39) | 5.46 (4.80) |
| Passes made | 43.61 (13.70) | 43.16 (14.17) |
| Touches | 60.34 (16.10) | 59.93 (16.54) |
| Catch-and-shoot FGA | 3.65 (2.14) | 3.74 (3.08) |
| Pull-up FGA | 2.74 (2.47) | 2.67 (2.52) |
| Rim FGA defended | 3.75 (2.15) | 3.81 (2.61) |
| Deflections | 2.35 (1.46) | 2.12 (1.46) |

Broad volume means are similar across the boundary. Dispersion changes are
material for some features, including catch-and-shoot attempts. These
comparisons do not separate provider changes from player composition or
style changes.

## Pre-2023 ablations

Three season-opening folds score 1,249 player-seasons, including 107 players
drafted before their debut-season opener in the scored draft year. All
candidates work from the same box-v1 plus draft baseline and earlier season
training labels. The rookie slice represents the drafted class and leaves
undrafted debuts outside that contrast. Changes are MSE with paired
player-clustered 95% intervals.

| Feature block | Intended comparison | Δ [95% CI] |
| --- | --- | ---: |
| Lagged offensive tracking | Offense overall | −0.01132 [−0.02678, +0.00335] |
| Lagged rim and hustle | Defense overall | −0.00323 [−0.00768, +0.00143] |
| Combine | Rookie offense | +0.00429 [−0.00050, +0.01136] |
| Combine | Rookie defense | +0.00067 [−0.00006, +0.00221] |
| Combine | Defense overall | +0.00282 [+0.00032, +0.00537] |

The modern-only training sensitivity retained the direction of the lagged
offense and rim/hustle point estimates and both intervals still crossed
zero. No family passed this screen. The backfill remains available for
diagnostics without changing the R4 defaults.

```sh
rosters=data/raw/player-identity-2026-11-29
uv run --locked --extra pilot --extra openrapm --extra rapm python -m bil.features.lagged_tracking \
  --output data/processed/lagged-tracking-v1-release --roster-root "$rosters" \
  --official-ids data/raw/nba-draft-2026-12-07/draft_*.parquet "$rosters"/sportsdataverse-rosters/rosters_*.parquet
uv run --locked --extra pilot --extra openrapm --extra rapm python scripts/lagged_tracking_validate.py \
  --tracking data/processed/lagged-tracking-v1-release --output /tmp/lagged-tracking-results.json
```
