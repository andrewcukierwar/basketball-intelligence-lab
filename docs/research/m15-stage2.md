# Stage 2 of the skills challenger: its ratings do not match APEX's (#1038)

> **Superseded.** The maintainer kept #1038 open and asked for a design closer to the plan: [second design](m15-stage2-spm.md). Two corrections: the target here was actual points with half of each shot's result replaced by its expected value, not a mean of three targets as registered, so free-throw luck was not adjusted. (Games without shot locations used half actual and half luck-adjusted points.) And the prior's +0.195 below is against APEX's full ratings, not its prior.

**The challenger fails gate 1 and stops.** In the same small game model, with the same T−30 minutes, its ratings miss margins by 0.062 more than APEX's [+0.017, +0.110] on 3,619 games. The bar was +0.02. Mixed with APEX's ratings they gain 0.001 [−0.012, +0.010]; the bar was 0.02. Evidence class: **Experimental**, retrospective. Design and settings were [registered](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1038#issuecomment-8199562527) before any score. No EPM output or market data was read.

## Gate 1

Seasons 2018–19 to 2020–21. RMSE of the home margin in points; intervals from draws of whole weeks.

| Ratings | All 3,619 games | Against APEX | 3,369 regular-season games | Against APEX |
|---|---|---|---|---|
| APEX | 13.154 | | 13.151 | |
| Stage 2 | 13.216 | +0.062 [+0.017, +0.110] | 13.208 | +0.057 [+0.007, +0.107] |
| APEX and Stage 2 | 13.153 | −0.001 [−0.012, +0.010] | 13.149 | −0.002 [−0.013, +0.010] |
| JALEN v1 | no playoff ratings | | 13.156 | +0.005 [−0.023, +0.031] |

Against APEX by season, Stage 2 is +0.092, −0.004 and +0.091. The ratings alone are clearly worse than APEX's, since the whole interval lies above zero. That the gap exceeds 0.02 is the point estimate, not proven: the interval starts at +0.017. The blend is the firmer result, because its whole interval excludes the gain of 0.02 it needed. The game model holds only the ratings, home court and rest, so its errors are larger than those of the full APEX H2 (13.101 on the same games).

2021–22 to 2023–24 was to be scored only after a pass. **It was not scored.** 2024–25 onward stays closed.

## Gate 2

With gate 1 failed this only describes the prior.

The prior fitted on lineups scaled to one team's possessions changes the squared error per possession by −0.07 [−0.36, +0.22] on 711,262 possessions of 2018–21, from 6,229.65. That is no evidence of a gain, so Stage 3 has no support from either gate.

Load does move players in the expected direction (1998–99 to 2015–16): 0.10 more load comes with 0.8 points less two-point accuracy, 0.7 less three-point accuracy and 6% more assists. The prior simply does not predict possessions better for knowing it.

## What was chosen on earlier seasons

| Setting | Chosen | Offered |
|---|---|---|
| Pull toward the first layer | 320,000 | 5,000 to 320,000 |
| RAPM half-life | 400 days | 400, 800, 1,600 |
| RAPM pull | 8,000 possessions | 2,000, 4,000, 8,000 |
| Center | today's prior | today's, or the prior of the time |
| Less pull for little-known players | yes | yes, no |

The first three lie at the edge of what was offered. A wider search might have found slightly better values, but the grid was fixed in advance and was not widened after the result. The strongest pull toward the first layer won. What the newer skills add by themselves was not isolated.

## After the score

Described on the same games; it decides nothing.

- The prior without the RAPM is 0.195 worse than APEX's ratings [+0.120, +0.265]. The RAPM recovers two thirds of that.
- The loss is +0.048 [−0.037, +0.139] in the first 60 days and +0.070 [+0.016, +0.124] later.
- Game sums from Stage 2 and APEX correlate at 0.966.

**Inferred:** the skills forecast their own stats better (27 of 28 passed in [Stage 1](m15-skills-stage1.md)), but that does not reach margins, as in JALEN v4. APEX's and JALEN's ratings are level, and the new ones add almost nothing to APEX's. On these seasons, a third way of rating the same players finds little that the first two missed.

**Limits.** APEX's ratings were developed with these seasons in view, which favors them. This tests one design with one linear prior; it does not show that every skills-based rating would fail.

## Checks

- The RAPM equals `fit_prior_rapm`, the repository's iterative prior solver, on a small design (player effects compared around each side's mean). That is the closed form behind `epm_v2`, not a replay of its season runs.
- Shuffling every result from a day on left the ratings of that day and before unchanged, to the last digit.
- Wiping a day's box scores moved that day's skills by at most 1e-13, tested on three skills.
- The box skills through 2020–21 equal the thin slice's.
- Everyone on the T−30 lists has a rating. Two dates whose games have no possessions were first left out; this was fixed before scoring.
- The first run used scipy's Cholesky, which can fail silently on macOS (#691). Tuning, ratings and both gates were run again with the approved solver and unchanged settings. It had done no harm: the daily ratings agree to 2e-14, and the choice and every gate figure are the same. The repeat also applied the fix for dates without possessions to the tuning, which moved some losses by up to 0.001 out of 6,055.
- GPT-6.3 Astra reviewed the design before registration and the code before scoring. It found that gate 1 would have computed, though not shown, errors for 2021–24. That was fixed first. After the scores it agreed with Claude to stop and saw no sign of a bug.

## Run it

```sh
python scripts/m15_stage2.py {skills,prior,tune,daily,gate1,gate2,why} TABLE UPSTREAM JALEN OUT
```

About 9 minutes in all with three workers. `check` refuses to run, because gate 1 failed.
