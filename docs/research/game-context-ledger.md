# Game-context ledger v1 (#488)

Historical results from the original run. See the [December audit and corrected results](m12-data-remediation.md) for the current evidence and artifact paths.

The original retrospective ledger contained 65,064 team-game rows across
32,532 completed games from 2001–02 through December 8 of 2026–27.
The v3 audit completes venue and travel coverage for #488. Verified
team-game coach appointments are tracked in #524 and prospective capture
in #483. The [dated coaching ledger](game-context-coaching-pilot.md)
documents its separate sources and its full historical coverage. It has a
pregame coach column and a separate postgame game-night coach column.

## Sources and pregame boundary

The NBA schedule defines canonical game and team IDs, date and result.
ESPN venue and attendance fields join through the published exact
NBA-to-ESPN crosswalk. Ambiguous game or venue matches abort the build.
The manifest binds all input asset hashes and the output digest. The
completed-game build excludes 892 scheduled or unplayed entries. As of
the latest schedule snapshot, those entries lack verified previous-game
travel paths. [NBA schedule release](https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/nba_stats_schedules)
[ESPN schedule release](https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/espn_nba_schedules)
[Game-ID crosswalk](https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/nba_crosswalk)

Previous-game date, rest days, back-to-back, three in four, four in six
and streak position use completed games strictly before the fixture date.
The ledger updates regular-season standings only after emitting every game
on the slate. Record rank uses common win percentage with shared ties.
Games back uses the current eighth or tenth record, depending on the
play-in era. The conservative elimination flag requires enough teams to
have already won more games than the team can reach under an 82-game upper
bound. This flags cases provable without tiebreakers. Lottery record rank
is a pregame rank by win percentage. Lottery odds and official
tiebreaker-dependent seeds remain unavailable. The reconstructed final
regular-season wins and losses match all 420 team-seasons from 2012–13
through 2025–26 where the pinned standings release is available for this
audit. The 2026–27 standings file failed the older inventory's digest
check. No terminal standings data is used in daily features.

## Venue and coach coverage

Venue names are available for 64,520 team-games, neutral-site flags for
65,042, arena-to-arena great-circle distance for 49,260, and offset changes
for 63,390. Coordinates come from a pinned arena inventory and verified
same-building name aliases. Missing coordinates leave distance unavailable.
Time-zone changes compare IANA UTC offsets on the fixture date. The Denver
and Salt Lake City feature uses city-level elevation references and covers
only those two cities. [Arena coordinates](https://github.com/mattdspecht/NBA-Contextual-Modeling/blob/035ab85f0682475fd106d24976bb0be8eb2a59a3/datasets/assets/arena_coords.csv)
[Denver elevation](https://www.denvergov.org/files/assets/public/v/1/finance/documents/financial-reports/pafr/pafr-2025-final.pdf#page=2)
[Salt Lake County elevation](https://saltlakecountyem.gov/wp-content/uploads/2026/02/SLCo-MJHMP-Volume-2_2026-02-20.pdf#page=944)

All 172 Bubble games are marked neutral. All 1,171 COVID-season games
have an era flag. The 578 games reporting zero attendance and 593 with
positive attendance are postgame descriptive strata. No per-venue crowd
restriction rule is established and attendance does not enter the
pregame predictive models. The five ADR-0017 regular-season games carry
verified neutral flags. They are Mexico City `0022400147`, Vegas
`0022401229` and `0022401230`, and Paris `0022400621` and
`0022400633`. The NBA Cup final is marked separately by its `006`
game ID and also neutral. [Bubble restart schedule](https://www.nba.com/news/nba-schedule-release-2019-20-season-comeback-official)
[2024–25 schedule announcement](https://pr.nba.com/2024-25-nba-regular-season-schedule/)

The verified coach-input schema accepts team ID, coach ID, an effective
interval, witnessed announcement date, source, and offseason, interim
and midseason tags. The date rule rejects same-day or later announcements
and overlapping eligible appointments. No verified game-level coaching
archive was found for the whole requested span. Every coach field in
the delivered snapshot is null. Coverage cannot be inferred from
season coach totals or coach technical fouls.

## Pregame diagnostic

The mean designated-home margin is +3.01 points in 26,861 ordinary games,
+1.35 in 172 Bubble games, −4.00 in 20 other neutral games, −0.06
for 578 COVID games reporting zero spectators, and +2.38 for the 593
reporting positive attendance. The site groups differ in composition
and the small neutral group has a 2.72-point standard error. These
are descriptive comparisons.

Four chronological tests score 4,957 games from 2019–20 through 2022–23.
The baseline is a designated-home intercept and the signed B2B
difference. All added features are known or reconstructed strictly
before each scored day. The standings block carries most of the lift.

| Candidate | Margin RMSE | Home-win log loss |
| --- | ---: | ---: |
| Home and B2B | 14.57188 | 0.68786 |
| Arena era and neutral | 14.57957 | 0.68764 |
| Schedule and travel | 14.54403 | 0.68602 |
| Standings | 13.82874 | 0.65026 |
| All supported fields | 13.82190 | 0.64934 |

No coach comparison could be scored. The travel block improvement is
small and the regime block worsens margin error. No change to the R4
game head accompanies this exploratory result.

```sh
uv run --locked --extra pilot --extra openrapm python -m bil.data.game_context \
  --coordinates data/raw/m12-sdv/arena-coordinates.csv --output data/processed/game-context-v1-final
uv run --locked --extra pilot --extra openrapm python scripts/game_context_validate.py \
  --ledger data/processed/game-context-v1-final --output /tmp/game-context-results.json
```
