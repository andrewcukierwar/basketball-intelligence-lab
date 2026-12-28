# M15 · Audit of the APEX inputs (#1001, #1003)

## Which inputs are really there

`scripts/m15_lineage.py` traces the 38 skill inputs that reach a forecast: those of the head and those of the two learned rating priors. The builder writes a missing value as zero, so the script repeats that step without it and counts the rows with positive T−30 minutes (bundle `check-1000-82e80533`). The full table by season and phase is [m15-feature-lineage.csv](m15-feature-lineage.csv).

Share of regular-season player-games with a missing value:

| Inputs | 2017–18 to 2025–26 | 2026–27 to Dec 27 |
|---|---:|---:|
| Rolling box, hustle and shot-clock inputs | 0.1–3.1% | 1.5–2.2% |
| Prior-season tracking and shot zones | 15–22% | 13–14% |
| Clutch | 20–25% | 20% |
| Isolation attack / defence | 48–59% / 27–41% | 50% / 29% |
| Combine size | 33–39% | 40% |
| College | 88–93% | 90% |
| G League | 79–97% | 81% |
| EuroLeague | 98–100% | 99.5% |

- **None of these inputs collapsed this season.** Every joined player had a rating.
- **Draft strength is the exception.** The builder gives an undrafted player and one whom its draft file lacks the same zero, so its missing share is blank in the table. Zeros rose to 29% of rows, from 16–24% before: gap 2 below.
- Missing tracking values mean a rookie or a player without minutes last season. The head reads them as average.
- Box-outs do not exist before 2017–18. The G League peak of 96.5% is 2022–23, from the lost 2021–22 season. A repaired copy exists and is not used (#1003).

## Two gaps to act on

**1. Hustle and shot-clock data stop without a word.** Both come from files built by hand on December 25. They hold 452 of 465 games, up to December 23. A daily run from January 1 would keep reading them while deflections, screens, contests, box-outs and late-clock shots slowly turn into zeros. As a test, `scripts/m15_stopped_sources.py` stops the files on 2024-01-01 with the ratings unchanged. H2 margins then moved by 0.11 points on average from February to April and 0.73 at most. RMSE rose by 0.006 [−0.005, +0.016], so there is no clear loss. The builder now counts the missing games, prints a warning and records them as `source_gaps` in `upstream.json`. Refreshing the files daily still needs a job.

**2. The 2026 draft class is rated as undrafted.** The builder's draft file ends with the 2025 draft, so its learned priors take this season's rookies for undrafted players. `scripts/m15_rookie_draft.py` replayed all ratings with the class added from the #1017 supplement. Ratings before this season stay exactly the same. On December 27, for players with projected minutes:

| Players | Number | Average change in net rating | Largest |
|---|---:|---:|---:|
| 2026 lottery picks | 14 | +0.48 | +0.73 |
| Other 2026 picks | 35 | +0.13 | 0.42 |
| Everybody else | 538 | −0.02 | 0.05 |

Through player ratings alone, that moves a team by 0.14 points per 100 possessions on average and by 0.68 at most. Nobody scored this against results: this season's games are not used to choose a model. It is a correction of a known fact, not a tuned change. Using it needs a refreshed draft file in the builder and the maintainer's word, because it changes the forecasts of the coming trial.

## Do later games change earlier inputs?

`scripts/m15_future_rows.py` repeats the builds instead of reasoning about them.

- **Possessions, box logs, rosters, rotations and 101 enrichment columns** were rebuilt as of December 15. All 3,053,288 player-days, 377,249 rotation rows and 73,357 possessions up to that day equal those of the December 27 build. Eight roster rows differ, all from one player who has two games dated 2007-12-19 (a replayed game). They touch no season that the head uses.
- **Ratings.** All 31 seasons were replayed with every possession result and box score from 2024-02-01 on multiplied by 1.5, and later enrichment altered too. All 1,112,823 player ratings and 51,960 team ratings up to that day are identical. All 397,994 and 17,730 after it moved, so the change did reach the model.

- **Minutes model.** From 2024-02-01 on, each team's minutes were turned round (the most went to the player with the fewest) and starters swapped with the bench. Injury reports of later days were removed. Rebuilt that way, all 460,040 player rows up to that day have the same 71 inputs, and all 406,993 forecasts of chance to play, minutes, chance to start and T−30 minutes are identical. After it, every input row and all but 2 of 152,965 forecasts moved, and 6,454 more dropped out with the reports.
- **A stronger run by the independent reviewer** covered the inputs of 2022–24. It also removed 15% of the later box players at random, marked everybody inactive, and altered later contract marks, rest and seeds. All 86,980 rows up to the day stayed the same, and all 27,058 after it moved.

Some inputs of the minutes model were read as they are, so these runs say nothing about how they were made:

| Input | Dated? |
|---|---|
| Minutes projection of the older shared model | By game; its own build was not tested |
| Standings, rest and coach table | By game. The reviewer recomputed wins and losses for 23,958 team-games and all agree. Seed, elimination, rest and coach were not checked |
| Injury submissions and two-way marks | Yes, published by T−30 |
| Position and height | **No**, one list for all seasons |
| Pick protections | By season only |
| Birth dates | No, but they do not change |

## Sources behind the season's inputs

| Source | Coverage 2026–27 | Lag | Join to a forecast |
|---|---|---|---|
| Box logs | 465 of 465 games | Next morning | Earlier days only, tested above |
| Play-by-play possessions | 454 of 465 | Next morning, some later | As above |
| Matchups | All but the newest nights | One night, once two (#1020) | Not an APEX input |
| Hustle, shot clock | 452 of 465 | Until rebuilt by hand | As above |
| Player tracking (touches, speed) | 0 processed | – | Not an input |
| Prior-season tracking, zones, Synergy | Last season | Yearly | Season before only |
| Draft, combine | Through the 2025 draft | Yearly, by hand | Gap 2 above |
| College, G League, EuroLeague | Through summer 2026 | Yearly | Season before only |

All are free and for private, noncommercial research ([data sources](../data-sources.md)).
