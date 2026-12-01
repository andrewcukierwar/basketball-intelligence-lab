# Rebounding and movement tracking aggregate preflight (#257)

**December 1, 2026.** Bounded retrospective source audit. Verified four public SportsDataverse release assets against #216's already pinned inventory. The sample spans 2017–18 and 2024–25, with separate regular and playoff partitions. It uses official player box keys, minutes and rebound counts only for reconciliation. No #42 or 2026–27 values, predictive fits, or recurring fetches. [SportsDataverse archive](https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/nba_stats_leaguedash) · [NBA glossary](https://www.nba.com/stats/help/glossary)

## Coverage and usable features

| Season and stage | Positive-minute box players | Rebounding ID matches | Speed/distance ID matches | Box player-games | Sum of rebounding GP | Sum of speed/distance GP |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2017–18 regular | 540 | 527 | 540 | 26,104 | 23,167 | 25,981 |
| 2017–18 playoffs | 210 | 199 | 210 | 1,729 | 1,485 | 1,729 |
| 2024–25 regular | 569 | 564 | 569 | 26,303 | 23,239 | 26,305 |
| 2024–25 playoffs | 219 | 206 | 219 | 1,804 | 1,553 | 1,804 |

Both families have one row per NBA player and season type in `Totals` mode. Rebounding matched all 545 regular-season player-seasons with at least 1,000 official minutes. Below 250 minutes, it matched 124 of 137 in 2017–18 and 122 of 127 in 2024–25. There were no tracking-only IDs. Player-level row coverage does not attest each underlying game. Speed/distance sometimes reports more games than the count of positive-minute box rows. Rebounding GP more often agrees with games in which the player recorded a box rebound than with speed/distance GP, with agreement of 370/527 and 515/564 in the two regular seasons. That is an observed association, with the inclusion rule still unverified. Use neither value as an independent optical-frame coverage denominator.

- **Rebounding.** All 1,091 regular-season rows had a positive adjusted total opportunity denominator. Adjusted defensive denominators were positive for 525 of 527 and 563 of 564 regular-season rows. Every row with a positive total denominator reconciles reported adjusted conversion to total rebounds divided by chances minus deferrals within 0.000501. The files have counts of contested and uncontested rebounds but no contested-versus-uncontested chance split. The two classified counts differ from the total on 308/527 and 266/564 regular-season rows. Avoid interpreting this as conversion conditioned on contest and keep opportunity rate separate from conversion. A dated, exposure-shrunk adjusted conversion feature is the strongest incremental candidate for a future RAPM-target test. [NBA glossary](https://www.nba.com/stats/help/glossary) · [SportsDataverse schema and contest limitation](https://sportsdataverse-py.sportsdataverse.org/docs/0.0.74/nba/reference/additional)
- **Speed and distance.** All box IDs joined, and 1,108 of 1,109 regular-season rows had positive overall minutes, average speed and distance. Offense and defense distance aggregates add to total distance within 0.1 miles, consistent with rounded fields. The season tables supply no separate side-specific time denominator, lineup, assignment or event context. The fields are candidates for workload and role controls. Testing defensive impact requires incremental value after box minutes, age and role.

## Timing and next gate

The four assets share an August 13, 2026 publisher update date, after both sampled seasons. Exact local verification occurred in December. Each file is a season-type aggregate with no game/date grain. These files can support explicitly retrospective exposure and later-season design checks. Strict historical availability requires independently witnessed versions known at the prediction origin. No row supports same-season pregame inference. No change to the existing tracking capture set or cadence is proposed.

Before modeling, verify information stability and missingness across the intervening years. A subsequent bounded comparison would keep denominators explicit, test adjusted conversion and opportunity together against matched independent RAPM targets, and introduce speed/distance only where incremental value can be isolated. Dropping the contested conversion hypothesis at this checkpoint follows directly from the available columns.

The separate Python census reproduces the SQL coverage counts and records the GP and contest-count discrepancies. Both outputs repeat byte for byte on the local runtime. Pinned inputs and replay scripts are stored privately under `data/raw/tracking-aggregate-preflight-257` and `data/processed/tracking-aggregate-preflight-257`. Output SHA-256 `84bc5d124370f33573a1a8ac66d28cd016b6a50d26b00aafd8cb394f700958f5` for the coverage audit and `2b34a370380dabf397e14e145c7fc89d52af80a78be78a5bc0e43879489b66a5` for the separate check.

## Expanded historical audit

The second pass covered every season from 2017–18 through 2024–25. All 16 asset digests matched the pinned release inventory. Each family kept an identical schema and separate `Totals` partitions. The independent check repeated both joins and player-game counts.

| Partition | Box player-seasons | Rebounding matches | Speed/distance matches | Positive adjusted defensive rebound denominators |
| --- | ---: | ---: | ---: | ---: |
| Regular season | 4,424 | 4,347 (98.26%) | 4,424 | 4,332 |
| Playoffs | 1,744 | 1,645 (94.32%) | 1,744 | 1,624 |

All 2,119 regular player-seasons above the 1,000-minute threshold matched rebounding. All 77 missing regular-season matches had fewer than 250 box minutes. Adjusted total rebound conversion reconciled in all 5,992 included regular and playoff rows, and 2,355 rows had contested plus uncontested counts different from total rebounds. This supports a test of adjusted total or defensive conversion using separate opportunities, with missing exposure retained. The contested-conversion estimand remains unsupported. Speed/distance had positive overall observations for 4,418 regular and 1,738 playoff player-seasons. Its reported GP exceeded the positive-minute box count for 20 player-seasons.

These dates cover the documented modern defensive-tracking era through the last eligible comparison season. The expanded audit establishes column and coverage stability, while strict historical availability remains unavailable. No 2025–26 or current-season features were opened. Expanded coverage and semantics outputs reproduce byte for byte at SHA-256 `564b3bb7487d8cc879cc004cb2f626c8d67fedd0f58cc0f93e00f82b9be94fa1` and `36c1e75caff9b74e69acf05664947d88b74c9c11195d5819af15c737857ce963`.
