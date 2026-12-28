# M15 · Rescheduled games and historical T−30 cutoffs (#1001, #1002, #1004)

Branch fix/m15-rescheduled-tips from c491405a. The archived ESPN crosswalk can retain a postponed game's original tip. The old SQL reproduced the original cutoff choice, so it passed despite stale dates. Keep it labeled for the archived build. For season ends through 2026 the minutes loader now uses ESPN only if its tip falls on the game context date in Eastern time, then tries the schedule mirror on the same criterion. Neither matching leaves no timestamp and therefore no historical injury or contract marks. The existing live schedule path is unchanged. Same-day time revisions and ambiguous multiple source entries are not resolved by this change.

Across 15,439 historical games in 2014–15 through 2025–26, all selected tips now match the context date. Four changed. Historical T−30 report coverage for 2025–26 regular season is 2,452/2,460 sides. The six previously missing sides all have reported lists by T−30. Eight pending-only sides remain. This supersedes the no-submission count in #1002, not the archived file. Printed publication time cannot establish capture. Rerunning m15_historical_news.sql with historical_cutoffs.tip replaced by the corrected tips left the selected 31 late scratches across 25 team-games and historical allocation errors unchanged. This rerun still used archived minute projections.

| Game | Old ET date | Corrected ET date | Half-L1 shift across both teams |
|---|---|---|---:|
| 0022500529 | Jan 8 | Jan 29 | 31.73 |
| 0022500644 | Jan 24 | Jan 25 | 2.30 |
| 0022500651 | Jan 25 | Mar 18 | 65.18 |
| 0022500652 | Jan 25 | Mar 31 | 61.29 |

Verification used check-1000-82e80533 context and its recorded refresh. For an isolated in-memory run set day to 2026-06-30 with no stand-ins. The loader initially required the live snapshots directory even for zero live games. Stubbed only load_2026_27_live_injuries to assert an empty slate and return two empty frames. Ran load_all_inputs, load_shared_minutes_2027 and build_feature_panel. Confirmed max season end 2026. Restricted run_walk_forward's evaluation loop to 2026 only, retaining all historical training rows. Compared on game, team and player keys with zero for absent candidates. No current-season fitting or scoring.

The panel contained 597,751 rows. The 2026 fold produced 49,772 rows across 1,315 games, eight new rows, zero lost and 106 changed shared projections above 1e-8 minutes. Maximum absolute shared change 24.70 minutes. No other game moved above 1e-7 summed absolute minutes. All 2,630 team totals matched 240 to within 2e-13. The 73 APEX and M15 tests, Ruff and mypy passed. No frozen files replaced. Future builds may change the next season's fitted minutes because corrected historical features enter its training set. Rehearse the complete downstream build separately before adoption.
