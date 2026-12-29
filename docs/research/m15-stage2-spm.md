# Stage 2, second design: SPMs on RAPM labels (#1038)

**The label-based prior is much better on possessions, but the ratings still trail APEX's on games.** On 3,943 games of 2021–24 they miss margins by 0.050 more than APEX's [+0.004, +0.096], where at most 0.02 was allowed. Blended with APEX's they gain nothing: +0.000 [−0.014, +0.015], where a gain of 0.02 was needed. Evidence class: **Experimental**, retrospective. [Registered](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1038#issuecomment-8200971156) before scoring; each window was scored once. No EPM output or market data was used. 2024–25 onward stays closed.

The maintainer asked for this after the [first design](m15-stage2.md), which had fitted its prior on possessions, had three settings at the edge of their grid, and had no luck-adjusted target.

## Is the prior competitive? Yes

Share of error removed on 2017–18 regular-season possessions, which the search had not seen, relative to JALEN's box prior.

| Prior | Share |
|---|---|
| JALEN v1's box prior | 100% |
| **Box and tracking SPMs on labels** | **97.7%** |
| Fitted on window totals instead of pre-game skills | 95.9% |
| Box SPM alone | 95.4% |
| First design, fitted on possessions | 86.0% |

It passed the bar of 90%. Defensive tracking adds about 2 points of that.

## Settings

All daily RAPM settings finished inside their grids, and so did the label pull and the box ridge. The tracking ridge and the label window did not.

| Setting | Chosen | Error rises on both sides |
|---|---|---|
| Label pull | 1,000 possessions | yes |
| Box ridge | 0.03 | yes |
| Tracking ridge | 0.0001, its limit | flat: 0.02 of 12,929 across the last four steps |
| Tracking share of the defensive prior | 25% | yes |
| Label window | 3 seasons, the shortest offered | 5 and 8 nearly equal |
| RAPM half-life | 400 days | yes |
| RAPM pull, offense and defense | 16,000 and 8,000 | yes |
| Extra uncertainty | 4 | yes |

**Targets.** For the labels, plain actual points predicted later actual points best. For the RAPM, 75% actual and 25% luck-adjusted did. Expected points from shot location added nothing in either.

## Games

Margin RMSE in the same small game model with the same T−30 minutes. Intervals from draws of whole weeks.

| | APEX | New ratings, against APEX | Blend, against APEX |
|---|---|---|---|
| **2021–24, 3,943 games** | 13.339 | +0.050 [+0.004, +0.096] | +0.000 [−0.014, +0.015] |
| 2018–21, 3,619 games | 13.154 | +0.043 [+0.000, +0.086] | +0.004 [−0.012, +0.020] |
| Both, 7,562 games | 13.251 | +0.046 [+0.014, +0.077] | +0.002 [−0.009, +0.013] |

In regular-season games JALEN v1 is +0.006 [−0.016, +0.028] against APEX over both windows. The first design was +0.062 on 2018–21, so the redesign recovered about a third of that gap. No route passes.

## Spread calibration

- **Raw sums are too wide.** The real margin moves by 0.67 to 0.88 per point of the new ratings' sum, and by 0.59 to 0.78 per point of APEX's.
- **The game model corrects this.** Its forecasts have slopes of 1.06 [1.01, 1.11] for the new ratings and 1.07 [1.02, 1.13] for APEX: slightly too *narrow*.
- **Home court:** no clear bias in 2021–24 (mean miss −0.04 [−0.42, +0.36]). In 2018–21 home teams did 0.4 points worse than forecast, with seasons partly without crowds.

These are the small game model's forecasts, not APEX H2's. A slope of 0.906 and a home bias of +0.79 on 2026–27 point the other way. Model and season both differ, so these results cannot say why.

## What this says about the EPM gap

- Three sets of ratings built in different ways (Kalman, joint state-space, SPM and RAPM) sit within 0.05 of each other, and this one adds nothing to APEX's.
- It does **not** show that EPM's ratings lack an edge. EPM may use tracking data we do not have; its inputs are undisclosed. This test cannot see that.
- A better possession score did not carry over to games. The new prior alone is 0.256 worse than APEX's ratings on 2018–21, the first design's 0.195, although the new one was clearly better on possessions. The cause is not known. Possession error is therefore a weak guide for choosing ratings meant for margins.

**Limits.** APEX was developed on 2018–24, which favors it in both windows. The new ratings had not been scored on 2021–24 before, but each Stage 1 skill had.

## Checks

- Shuffling every result from a day on left that day's and all earlier ratings unchanged.
- A player who appeared without being on the T−30 list could first update his own prior that morning. Astra found this while a first tuning run was under way; that run was stopped, and the fix came before the final tuning and any game score. Removing 1,261 such rows now changes no prior.
- Labels equal the repository's context RAPM on a small design.
- GPT-6.3 Astra reviewed the design, the SPM code before the prior's gate, and the RAPM and scoring code before any margin was seen.
- Two choices were made after registration and before any score: each season keeps its own scoring level inside a window, and the prior's gate uses the regular season, because JALEN's stored prior lacks two playoffs.

## Run it

```sh
python scripts/m15_stage2_spm.py {sums,spm,prior,tune,daily,games,why} UPSTREAM JALEN REFERENCE SKILLS OUT
```

About 15 minutes with three workers. `games` refuses to run twice.
