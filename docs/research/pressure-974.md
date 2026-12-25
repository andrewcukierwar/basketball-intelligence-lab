# M15: shooting pressure and the readable game forecast (#974, #975)

**Original / Experimental.** 2026-12-25 · `retrospective_exposed`, `prospective_claim: false`.
[Locked protocol](pressure-974-protocol.md) · [Results and hashes](pressure-974-results.json)

**Keep JALEN v1.** Pressure did not qualify even for a forward shadow. The existing
[readable head](jalen-v4-protocol.md) on the new M15 data did better this season: 0.058 lower
margin RMSE than v1, with a paired 95% interval from −0.133 to +0.021. It still trails the
close by 0.087 [−0.139, +0.317]. These are differences in points, not betting returns.

[Follow-up #977](readable-977.md): readable was **worse** than v1 across the six prior seasons (+0.047 on 7,220 games).

## This season through December 23

Home margin including overtime. Lower RMSE is better. The first column has all 451 games
with v1 and a DraftKings close. The second has all four sources on exactly the same games.

| Forecast | 451 | 436 also with EPM |
| --- | ---: | ---: |
| JALEN v1, M15 (`joint_context`) | 14.174 | 13.886 |
| Pressure, primary | 14.227 | 13.941 |
| Readable v4, M15 | 14.116 | 13.827 |
| DraftKings closing spread | 14.029 | 13.742 |
| Displayed EPM game margin | — | 13.548 |

- These are rebuilt T−30 projections, not the site's mixture of archived and rebuilt forecasts.
  The close can include later news. No benchmark entered a fit or selected a feature or model.
- One of 452 finals, 0022600189, has no JALEN forecast. All 451 others have a complete close.
  Of 438 EPM rows in the private Dec 22 CSV, one lacks that forecast and one has no matching
  regular-season game (Dec 11 BOS–SAS). Dec 23's 15 games are not in that file.
  EPM is the **displayed margin**, signed by favorite, not HIB ratings weighted by actual minutes.
  The local copy dates to Dec 23, after games; pre-tip timing is unverified. See the
  [prior archive check](jalen-v4-results.md#yardstick-check-on-epm-2026-27-diagnosis-only).
- Readable minus EPM: +0.279 [+0.096, +0.454]. Only ten ISO weeks are represented. Intervals
  use 10,000 paired samples of Monday–Sunday blocks (seed 535), not a correction for selection.

## What M15 changed

Comparing the Dec 25 16:25:45 UTC `v3r4` and 16:56:18 `v3r5` runner replays on these 451
finals, **all 902 projected rotations matched**. v1 RMSE moved 14.204 → 14.174, a change of
−0.030 [−0.066, +0.007]; win log loss moved 0.6151 → 0.6131. The 17:29:21 run used here
also scored 14.174. This compares two nightly runs, not a randomized isolation of the data change.
The [recovery](../agent-runs/2026-12-25-live-season-v3r5.md) was already installed.

## The locked test

Pressure uses two-day team memory of late-clock attempts and excess threes, plus recent
minutes and 130-day screen assists weighted by projected minutes. Estimates ≤7 include
clock-off shots if their numeric estimate meets that cutoff. Features assume previous-date
records have arrived, unlike v1's extra day of delay for some context. The #946 clock
itself was calibrated on this season's timing data. None of that is witnessed forward evidence.

| Start years | Games | v1 | Pressure | Change, paired 95% | Shots only | Rotation only | Win log loss: v1 → Pressure |
| --- | ---: | ---: | ---: | --- | ---: | ---: | --- |
| 2020–24 development | 5,995 | 13.356 | 13.333 | −0.023 [−0.036, −0.009] | 13.340 | 13.349 | .6017 → .6009 |
| 2025 | 1,225 | 13.859 | 13.854 | −0.005 [−0.046, +0.038] | 13.849 | 13.862 | .5695 → .5700 |
| 2026 to date | 451 | 14.174 | 14.227 | +0.053 [−0.001, +0.105] | 14.245 | 14.157 | .6131 → .6164 |
| Later pooled | 1,676 | 13.944 | 13.955 | +0.011 [−0.023, +0.047] | 13.957 | 13.942 | .5812 → .5825 |

Pooled MAE worsened from 10.881 to 10.895. Shot pressure reversed direction. Do not
switch to the rotation ablation after seeing the result. Development improved in each of
five seasons, but the choice followed a broad search: e.g. depth-three boosted trees
on the full development features gained just 0.005 RMSE at 100 trees; grouped ridge with
35-day clock history gained about 0.006. Those screens are exploratory, not extra tests.

## Correction to the previous shadow results

The Dec 23 night included **15 placeholder margins**. A nonzero margin did not mean the
game was final. Those labels reproduce the original v1 13.991, v2 13.956, v3 13.984 and
readable 13.942, but not the actual scores. Using confirmed finals for the same predictions:

| Generation | v1 | v2 | v3 | Readable |
| --- | ---: | ---: | ---: | ---: |
| Dec 23, corrected | 14.227 | 14.195 | 14.218 | 14.152 |
| Dec 25, M15 | 14.174 | 14.157 | 14.174 | 14.116 |

The two generations differ in inputs. The readable fit is a weekly regression (1e−3 ridge as in the archived code) on home court,
v2 pregame rating gap, each side's back-to-back and empty arenas. The original fits cannot
use Dec 23 results for that week. Both readable results matched the separate private v4
calculation to 1e−10. No v3 job, signed archive, live forecast or rating was changed.
The private historical scorer must not be used on runner placeholders again.

The Dec 25 pool also carries five future games and one unfinished score, 0022600432. We
excluded the five by date. **One of 9,960** otherwise eligible margins disagreed with M15
box sums. The schedule and M15 both say 96–104, not 82–93. Use −8 for everyone, never −11.
A failed pre-score schedule check caught this; see [protocol amendment](pressure-974-protocol.md).

## Reproduction (private inputs only)

Model lock `e212e933`, graded code `3863f93b`, additional historical audit `5ada93c2`.
`RUN` contains trusted `shared.pkl`, `joint.json` and `capture/schedule.parquet` copied as
`schedule.parquet` from `nightly-20261225T172921Z`. Use fresh output folders. Source data:
[shot clock](shot-clock-946.md), [hustle](boxscore-tracking-hustle-capture.md),
[#936 box](mirror-tables-936.md), local DraftKings `20261225T201445Z` and private
`nba_predictions_2026.csv`. No individual forecasts, scores or prices are redistributed.

```sh
python -m bil.evaluation.pressure_974 "$RUN" "$DEV"
python -m bil.evaluation.pressure_974 "$RUN" "$FINAL" --later
python -m bil.evaluation.readable_975 "$RUN" "$GAPS" "$ARCHIVE" "$READABLE"
python scripts/pressure_974_benchmarks.py "$FINAL" "$RUN/schedule.parquet" "$LINES" "$EPM" --readable "$READABLE"
```

`ARCHIVE` is the v3 night's `forecasts.json` (for the earlier score, use the preserved
`forecasts-scored-2026-12-23.json`, **not** the regenerated file). `GAPS` is JSON of numeric
game IDs to `a+b-c-d` for each `(a,b,c,d)` in the private v3 lab's
`gm.project(R_v2, {**gm.ctx()['mins'], **s.minutes})` with that night's frozen caches.
These proprietary research inputs are required; the repo alone does not regenerate them.
The corrected grading schedule and pool stay fixed across generations. The first 5,995
scored rows were exactly unchanged by extending the replay.
