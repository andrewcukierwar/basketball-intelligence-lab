# Injury reports back to 2018, absence reasons and severity (#937)

**Date** 2026-12-24 · **Evidence** `retrospective_exposed`, `prospective_claim: false`, **Experimental**; the ledger is **Original**. [Protocol](absence-reasons-937-protocol.md),
committed before scoring.

**Answer.** Knowing why a player missed earlier games improves projected minutes at both cutoffs. Severity tiers do not, a separate availability model does
not beat the single one, and no arm improves v10's margins.

## One pregame ledger, 2018-19 to 2025-26

`python -m bil.data.injury_unified --output NEW` builds `data/processed/injury-unified-v1`: 2.4 million player rows and every team's submission state.

| Season | Player rows | Without an NBA id | Rows whose id was repaired | Rows from SportsDataverse |
| --- | ---: | ---: | ---: | ---: |
| 2018-19 | 29,023 | 0 | 625 | 29,023 |
| 2019-20 | 44,935 | 47 (0.10%) | 1,230 | 44,935 |
| 2020-21 | 37,385 | 0 | 55 | 37,385 |
| 2021-22 | 314,553 | 40 (0.01%) | 8,348 | 9,186 |
| 2022-23 | 312,751 | 60 (0.02%) | 3,607 | 572 |
| 2023-24 | 347,046 | 3 | 5,161 | 488 |
| 2024-25 | 371,290 | 377 (0.10%) | 4,971 | 433 |
| 2025-26 | 978,905 | 1,206 (0.12%) | 15,780 | 7,090 |

- **Most of the "11% without an id" named nobody.** About nine in ten of those rows say that a team had not submitted its report. They are now
  submission states, not players.
- **The PDF set lacked 719 reports** that SportsDataverse has. The 716 with an NBA team in them are filled in, with the source on every row.
- **Tiers were stale.** 388,939 PDF rows still had the tiers from before ADR-0094. Every row is now classified with today's rules.
- **Checks:** a repaired name needs exactly one listed player within two seasons; tried on the 4,150 season and name pairs whose id the sources give,
  it found 4,120 and was never wrong. Where
  both sources have a report, they agree on the status in all 1,038,916 shared rows. All 88,188 statuses that the v10 harness reads at 30 minutes, and
  all but two of the 59,940 at 24 hours, are in the ledger.
- **Clock:** `published_at` is the time printed on the report. Nothing is chosen by what happened in the game.

## Minutes

Mean absolute error over every projected player, counting zero for those who did not play. Change against #835's `trees`, 95% intervals, resampling weeks.

| Reports up to | Arm | 2018-19 to 2022-23 | Change | 2023-24 to 2025-26 | Change | Passes |
| --- | --- | ---: | --- | ---: | --- | --- |
| 30 minutes | v10 | 5.415 | +0.276 [+0.238, +0.317] | 5.102 | +0.309 [+0.277, +0.344] | |
| 30 minutes | `trees` | 5.139 | | 4.793 | | |
| 30 minutes | `severity` | 5.139 | 0.000 [−0.001, +0.002] | 4.789 | −0.004 [−0.006, −0.003] | no |
| 30 minutes | `reasons` | 5.109 | −0.030 [−0.041, −0.020] | 4.777 | −0.016 [−0.031, −0.002] | **yes** |
| 30 minutes | `both` | 5.108 | −0.031 [−0.041, −0.020] | 4.775 | −0.019 [−0.033, −0.005] | **yes** |
| 30 minutes | `split_short` | 5.156 | +0.018 [−0.004, +0.042] | 4.812 | +0.019 [−0.009, +0.046] | no |
| 30 minutes | `split_long` | 5.157 | +0.018 [−0.003, +0.041] | 4.827 | +0.033 [+0.007, +0.060] | no |
| 24 hours | v10 | 6.328 | +0.547 [+0.491, +0.604] | 6.183 | +0.446 [+0.408, +0.486] | |
| 24 hours | `trees` | 5.780 | | 5.737 | | |
| 24 hours | `severity` | 5.778 | −0.002 [−0.003, 0.000] | 5.733 | −0.004 [−0.007, −0.002] | no |
| 24 hours | `reasons` | 5.741 | −0.039 [−0.048, −0.031] | 5.701 | −0.036 [−0.047, −0.026] | **yes** |
| 24 hours | `both` | 5.742 | −0.038 [−0.047, −0.029] | 5.699 | −0.038 [−0.049, −0.028] | **yes** |
| 24 hours | `split_short` | 5.771 | −0.009 [−0.027, +0.012] | 5.708 | −0.029 [−0.057, −0.002] | no |
| 24 hours | `split_long` | 5.776 | −0.005 [−0.021, +0.014] | 5.728 | −0.009 [−0.035, +0.016] | no |

## Margins

RMSE change against v10's own minutes. None passes.

| Reports up to | Arm | 2018-19 to 2022-23 | 2023-24 to 2025-26 |
| --- | --- | --- | --- |
| 30 minutes | v10 | 13.055 | 13.706 |
| 30 minutes | `trees` | +0.009 [−0.007, +0.024] | −0.005 [−0.026, +0.016] |
| 30 minutes | `severity` | +0.008 [−0.008, +0.024] | −0.004 [−0.025, +0.017] |
| 30 minutes | `reasons` | +0.009 [−0.008, +0.025] | −0.005 [−0.026, +0.017] |
| 30 minutes | `both` | +0.009 [−0.008, +0.025] | −0.005 [−0.026, +0.017] |
| 30 minutes | `split_short` | +0.005 [−0.013, +0.023] | −0.007 [−0.033, +0.020] |
| 30 minutes | `split_long` | +0.005 [−0.012, +0.023] | −0.006 [−0.033, +0.021] |
| 24 hours | v10 | 13.153 | 13.863 |
| 24 hours | `trees` | −0.004 [−0.029, +0.021] | −0.009 [−0.048, +0.031] |
| 24 hours | `severity` | −0.003 [−0.028, +0.021] | −0.009 [−0.047, +0.031] |
| 24 hours | `reasons` | −0.002 [−0.028, +0.023] | −0.004 [−0.043, +0.036] |
| 24 hours | `both` | −0.002 [−0.028, +0.022] | −0.004 [−0.044, +0.036] |
| 24 hours | `split_short` | −0.007 [−0.034, +0.018] | −0.016 [−0.060, +0.027] |
| 24 hours | `split_long` | −0.008 [−0.035, +0.018] | −0.015 [−0.058, +0.027] |

## The two models apart

- **Model A, who plays.** Log loss falls with the reasons, from 0.2703 to 0.2638 at 30 minutes and from 0.3434 to 0.3374 at 24 hours in the choosing seasons.
  Later it falls from 0.2561 to 0.2527 at 30 minutes, and by 0.001 [−0.003, +0.001] at 24 hours. It learns from every game that v10 projects, with or without a report.
- **Model B, minutes of those who play.** Training from 2013-14 instead of 2018-19 helped in the choosing seasons (−0.014 minutes at 30 minutes) and hurt
  later (+0.013). More history is not better here, probably because rotations changed (**Inferred**).
- Multiplying the two loses to one model that sees everything, on absolute error. `split_long` was worse than `trees` later at 30 minutes.

## Use

- Minutes models should add the reason inputs. They are ready in `m12_absence_reasons.reason_row`, and need only finished box scores and inactive lists.
- The severity tiers stay a label for people. They are not worth a model input.
- Nothing live, sealed or enrolled has changed. #170's sealed minutes keep their inputs. The test used v10's Return-EB minutes, not #170's own model.

## Limits

- One of 19,018 team-games had too few players left after its report: Toronto on December 26, 2021. Every arm then keeps v10's minutes, including 178 for ten
  players listed out. #835 does the same, and the protocol did not say so.
- "Injured" also holds about 160 box score comments that say "rest".
- **Corrected after review:** 90 player rows carried another match-up's missing report, and one 2025-26 name (41 rows) got its id from a 2026-27 list. The
  ledger was built again. No scored input changed: the scores read neither the submission states nor that player.
- All seasons had been seen before in this project. With #835's list, 48 changes have now been tried on v10's margins and none kept.
- At 24 hours the base inputs still see last night's box score for a team on a back-to-back (#833). The new inputs do not.
- Official inactive lists cover nearly every game from 2005-06 to 2024-25 (35 regular-season games of 2024-25 have none). 2025-26 has them for few games, so "inactive" often reads as "other" there.
- The box score's `position` field marks about 19 players a game before 2017-18, so it was not used as a starter flag.

## Reproduce

```sh
python -m bil.evaluation.m12_absence_reasons forecast --lead 30 --data data --ratings bil-m12v2-out/684/final-r1/ratings.csv \
  --panel bil-m12v2-out/panel-cache-v2 --fixture bil-frontier-out/reference --shared bil-frontier-out/shared/shared.pkl \
  --suite bil-frontier-out/shared/suite.pkl --solver bil-frontier-out/831/inputs.pkl --known bil-frontier-out/835/run2 --output NEW
```

The same with `--lead 1440`, about 18 minutes for the two side by side, then with `score`. Scoring stops unless `base` and `trees` match #835 to 1e-9.
