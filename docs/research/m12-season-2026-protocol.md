# Protocol: the M12 candidates on 2026-27 to date (#864)

**Written before any 2026-27 forecast was viewed or scored.** Models are **Original**; the result will be
**Experimental**, `retrospective_exposed`, `prospective_claim: false`, because the games were already
played when the forecasts were made.

**Question.** Do the finished candidates hold up on a season nobody used to build them, and which one
should run live and feed M13?

## Data

[#861's dataset](m12-season-2026.md), October 20 to December 21, 2026: 433 games. One neutral-site game has
no designated home team, and the frozen loader leaves such games out, as it did in earlier seasons.
The [freeze manifest](m12-season-2026-freeze.json) pins the code, this protocol, the dataset and every
earlier sealed run the build is checked against.

## Entries

All use T−30 injury reports. The margin entries share v10's projected minutes and walk-forward game
fit; `scorers` uses #835's learned minutes, as #843 does. Each is
built through 2026-27 by `m12_live_season`, which must repeat that model's sealed 2021-22 to 2025-26
forecasts within 0.000001 (totals: 0.0001, the precision of the saved file).

| Entry | What it is |
| --- | --- |
| `v10` | The 11-arm ensemble, with the change below |
| `joint` | BIL-Joint (#863), unchanged |
| `joint_context` | BIL-Joint Context (#868), unchanged |
| `full`, `scorers` | Totals heads from #791 and #843, unchanged |
| References, not candidates | `pure` (#862's daily xRAPM-Pure), `plain` (#684 ratings; the same minutes from 2021-22, #684's own before), `v10_two_families` |

**v10 cannot run in full this season.** Six of its eleven arms (25% of the weight) are published outside
ratings with no complete 2026-27 feed. For 2026-27 games v10 uses its other two families, xRAPM and
SportsDataverse current impact, at their original 2:1 weights. Its game fit still learns from
earlier games with the full signal. This was tested only on sealed seasons: dropping the six for one
season changed RMSE by −0.019 to +0.014 points, and forecasts by 0.2 to 0.3 points on average.
`v10_two_families` drops them in every season.

**One timing fix.** v10 counts a box score once its player appears in any loaded possession file, so a
later game can add an earlier box score. This season that affects 9 player-games (39 minutes, all by
November 6). They are left out, as #862 does for its daily models. Earlier seasons keep v10's own rule, so its
sealed forecasts still match.

## Measures

Primary: margin RMSE difference, paired by game, with 10,000 draws clustered by week (seed 535).
Secondary: margin MAE and bias, win log loss, Brier score, calibration slope and win bias.
Subgroups (month, first ten games, back-to-backs) are descriptive.

Player ratings are scored on 2026-27 possessions with the lineups that played. The fit uses earlier
seasons only. 374 of 434 games have possessions. `joint_context` shares `joint`'s player ratings.

## Is the model overfitted?

A single 433-game sample is noisy, so its raw RMSE says little. The report compares this season with the
seven seasons from 2018-19 to 2025-26 that had games by December 21, each from its first game to that
day. 2020-21 had none.

A candidate's **gain** is `plain`'s margin RMSE minus its own. The scorer prints two flags for each:

1. its gain is below every earlier season's gain;
2. the whole 95% interval of its RMSE difference from `plain` is above zero.

Either flag is a warning, not proof. With no real decline, the first still appears one time in eight.
Calibration slopes, log loss and differences between candidates are shown against the same seasons
without a flag.

## Choice, fixed now

433 games cannot separate models that differ by a few hundredths of a point, so the best score here does not win.
The order before this season is `joint_context`, `joint`, `v10`. `joint_context` beat `joint` under #868's
locked rule, `joint` was level with v10 over eight seasons, and only the joint models run on inputs
available every day. The first entry in that order is selected unless this season shows it is worse than one
below it: the whole 95% interval of its RMSE or log loss difference is above zero.

This is a fixed working rule, not a test at a stated error rate. The season so far is about ten weeks,
so there are few independent clusters, and several comparisons are made.

Totals: `scorers` replaces `full` if its 2026-27 RMSE is lower **and** the pooled interval for 2018-19 to 2026-27
is entirely below zero. The pool is every game both heads forecast, which leaves out their warm-up in
early 2018-19. Both must forecast all 433 games this season. The results through 2025-26 were already
known, so this mostly asks whether the gain reverses.

## Betting lines

A separate command runs after scoring. It reports the RMSE gap to the opening and closing spread, and
#783's measure of whether lines moved toward each model: `sign(model − open) × (close − open)`, averaged
over games where the two disagree. The stored lines have no times, and T−30 injury news can come after
the open, so movement toward a model does not show that it knew first. None of this can change the
choice.

## Order of work

1. Commit the code, this protocol and the manifest.
2. Build every forecast from that commit. Each stage writes a receipt of its code, inputs and files.
3. Commit the hashes of those files, unopened.
4. Score. Scoring refuses any file that differs from step 3.

## What was already known

The build was rehearsed to check that it repeats earlier sealed forecasts. Rehearsals printed only
those gaps, hashes and game counts. The walk-forward fits read finished 2026-27 games to forecast later ones, as they
do in every season. One rehearsal used only games through December 3; the 324
forecasts it shares with the full build were identical. No 2026-27 forecast, error or model
comparison was printed or opened.
