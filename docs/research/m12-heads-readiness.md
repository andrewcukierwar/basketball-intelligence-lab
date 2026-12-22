# Multi-head extensions: status and gates before M13 (#790)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. All six heads are **Experimental** research code. None is live,
promoted or enrolled. This page authorizes nothing: each M13 slice still needs maintainer approval under #49.

## Heads

Each head has its own report, a protocol committed before scoring, matched baselines, and its failures on record.
Results are for 2023-24 to 2025-26 unless noted.

| Head | Main score, against its baseline | Calibration | Known failures |
| --- | --- | --- | --- |
| [Totals](m12-totals-head.md) (#791) | RMSE 18.21 against 18.72 | 80% ranges hold 80.1% | blowouts under-forecast: 18.9% against 21.0% |
| [Player lines](m12-player-lines-v2.md) (#792), with [learned minutes](m12-line-minutes.md) (#837) and [opponent inputs](m12-line-context.md) (#845) | points RMSE 5.85 against 6.10; all eight stats better | ranges within one point of their own target | rebound boost for absent teammates unclear on later seasons |
| [Joint simulator](m12-anchored-sim.md) (#795), with [learned minutes](m12-sim-minutes.md) (#839) | points + rebounds + assists CRPS 4.11 against 4.24 before #839 | total 81.2%, margin 80.1% | home and away score-error correlation 0.338 against 0.276 real; most combined ranges 1–3 points too narrow |
| [Partial and live games](m12-live.md) (#796) | live log loss 0.4395 against 0.4904 for clock and score | win chances within about 1.3 points in every tenth | starters add nothing to quarter or half forecasts; clutch margin ranges too narrow |
| [Actual impact](m12-actual.md) (#794) | descriptive; reconciles every game from 2021-22 to 2025-26 | mean shot value within 0.05 points in each tenth of forecasts | unallocated points narrowly over the limit in two seasons |
| [Seasons ahead](m12-horizons.md) (#793) | margin RMSE 14.34 against 14.49 one season out, given the line-ups that really played | games played 89%. Impact 79–82%, but against estimated ratings, so it checks the model's arithmetic only | back-to-back risk too low; ranges off for blocks, fouls and free throws |

## Shared rules

| Rule | How it is met |
| --- | --- |
| Offence and defence stay separate | totals reads xRAPM offence and defence apart; seasons-ahead and Actual impact report both sides |
| Player ratings hold no game context | impact ratings contain no home court, rest or team form; no head writes back to them. Minutes and missed-game forecasts do use rest |
| Prior, on-court part and uncertainty kept | #684's ratings split prior and residual with a standard deviation (`m12_impact_v2.py`); seasons-ahead impact reports spread |
| Minutes are a separate part | `Return-EB-v6` for one game, playoff rule and games-played model apart from it |
| Game head feeds players without leakage | totals and blowout forecasts, chosen on earlier games only, feed player lines. The simulator takes totals and pace from #791 and player means from #792. Its player errors are at most 0.1% worse |
| Hindsight cannot reach a forecast | #794's outputs are refused by a guard on forecast inputs |
| No market data | no head reads odds (ADR-0084) |

## Gates before a product slice

**For every slice:** the maintainer approves the slice and its data rights (#49), and constants are refitted each season. The
simulator's frozen home and away link was already off by 2023-24.

**By kind of output**

| Kind | Gate |
| --- | --- |
| Before a game (margin, totals, player lines, joint draws) | Runs on real pregame captures: T−30 here means the inputs v10 used in past data, not proven delivery (#783, #44). Forecasts sealed before tip, then scored on at least eight weeks and 300 games, with 95% of scheduled games covered (#283's numbers). Still beats its simple baseline; 80% ranges hold 77–83%, or within three points of their own target for whole-number stats |
| Live | Each forecast sealed when its game state arrives, with the feed delay recorded. Same sample size. Win chances calibrated in every quarter and in the clutch |
| Seasons ahead | Eight weeks cannot test these. Rolling backtests by horizon, forecasts sealed before each season, and ranges shown with every number |
| Descriptive (Actual, win probability added) | Reconciles to every final score, shows uncertainty, and is labelled as hindsight, not talent |

**For each slice**

| M13 slice | Heads | Extra gate | Ready to start? |
| --- | --- | --- | --- |
| #797 Player dashboard | Actual, v10 player ratings | play-type and defender data rights (#673) | offline, after approval |
| #798 Game forecasts and what-if | v10 margin, totals, minutes | fix the low blowout forecasts; test the what-if on real late scratches | needs #783 |
| #799 Fantasy | player lines, games played | narrower games-played ranges; show rest-of-season totals as ranges | daily lines first |
| #800 Props and joint outcomes | player lines, simulator | home and away link within 0.05; combined ranges within three points of target | not yet |
| #801 Season simulator | v10 margin, games played, playoff minutes | backtested win-total RMSE, and calibrated playoff and title odds; none exists yet | not yet |
| #802 Roster and trades | seasons ahead | salary data source; show 1–5 year ranges, which are wide | not yet |
| #803 Live win probability | live head | line-up-aware arm, as #803 asks (its gain was 0.0005 and it was not selected here); measured feed delay and a fallback | needs a live feed |
| #804 Prop-market benchmark | player lines, simulator | #784 policy, and separate prospective validation of #783, #792, #795 and #800 | blocked |

The numeric limits above are **Original** proposals. The maintainer can change them when approving a slice.
