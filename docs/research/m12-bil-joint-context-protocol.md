# BIL-Joint Context (#868) — protocol before Stress

**Original** model, **Experimental** result. `retrospective_exposed`, `prospective_claim: false`.
Question: can game context improve [#863](m12-bil-joint.md) without another rating estimator?
One entry, `joint_context`. No changes to `joint`, v10, enrollment, live jobs or 2026–27.

## Fixed formula

Start with exactly #863's sealed T−30 home margin including overtime and win probability.
Keep all its player and team O/D states, daily updates, box priors, uncertainty and game head.
Add home minus away of **2.5 × pressure − 6 × uncertainty − 0.05 × extra workload**
to the margin. Add 0.12 times that same change in points to the win logit, a fixed
approximation to the slope near even odds. All coefficients fixed here; no further fitting.

- **Pressure.** From this season's matured games in the benchmark pool, let R be games left
  out of 82 (72 in 2020–21). Zero with ≥30 left and throughout 2019–20 (bubble).
  For a win today versus a loss, calculate the increase in the chance of finishing in each
  top-k in the conference. Treat each team's remaining results as independent fair coins,
  splitting pairwise ties equally. For every possible final win count convolve 14 rival
  indicators, then average over a binomial R−1 for the team. Weight the gains for k=1…10 by
  (1,.6,.5,1,.5,1,.6,1,.6,1) in the play-in era from 2020–21; before that use
  (1,.6,.5,1,.5,.5,.5,1) for k=1…8. Take the square root of the sum, times (1−R/30).
  This emphasizes home court and postseason thresholds, with diminishing returns. It is a proxy,
  not a simulator: ignores tie rules, strength and schedule dependence, including today's opponent.
  Unmatured and missing games (five omissions in each of the last two Stress seasons) count as still to play.
- **Uncertainty.** Projected-minute-weighted average of #863's pregame player net standard errors
  (already scaled by 1.4; use 1.8 if absent). A proxy for reliance on less established players,
  **not** a team standard error or evidence that uncertainty itself lowers skill.
- **Extra workload.** Each player's projected minutes above their mean of the last eight projections
  available for them within 365 days (across teams, default 12 minutes, positive part only),
  averaged with today's projected minutes as weights. Both averages divide by 240.
- Start in 2018–19 with empty histories. Both rolling histories use only `known_ord < game_day`
  (`known_ord` is game date + 1); standings reset each season. Today's minutes are #863's
  Return-EB-v6 projection. No observed minutes today, published ratings or lines as inputs.

## Design record (not validation)

Only through 2022–23. Inspected about 50 residual relationships on sealed `joint` forecasts,
including schedule, form, rotation shape, injury load, player strength, uncertainty and standings.
The initial exploratory standings screen used earlier dates; **all race replays and the final
model use the stricter maturity rule**. A late standings effect was also visible in 2012–18
before full availability coverage. Prior exposed results include [#561](m12-environment.md)'s
race test, [#831](m12-strength.md)'s team form and #863's Stress scores.

Compared 14 standings transforms (including playoff cutoff alone, bottom-three, locked seed,
linear and square-root leverage) and seven small combinations with early-season-history fits
on earlier years. Linear race leverage was worse on the final two DEV years. Screened ~20
rotation proxies; uncertainty had a consistent sign but much of its apparent effect in 2020–21.
The three chosen slopes are rounded down in magnitude from a joint descriptive regression
on 2018–23 (3.45, −8.98, −.063). No inference from selected DEV differences.

| Fixed diagnostic or combination | RMSE change 2018–23 | 2021–23 |
| --- | ---: | ---: |
| Pressure only | −.0084 | −.0026 |
| Uncertainty only | −.0041 | −.0020 |
| Workload only | −.0027 | −.0029 |
| Pressure and uncertainty | −.0114 | −.0031 |
| Pressure and workload | −.0107 | −.0048 |
| All three, longer workload history | −.0123 | −.0022 |
| All three + bottom three and smaller pressure coefficient | −.0133 | −.0046 |
| **All three, chosen** | **−.0131** | **−.0045** |

Prefer no fourth term for .0002. The chosen combination lost .005 in 2019–20 and gained .042
in 2020–21. Selection, including these ablations and coefficient choices, favors the model.

## Lock and decision

`bil_joint_context_run dev` truncates the shared cache before feature work. Use #863's
committed records, checked forecast hashes and private ratings files (hashes first pinned
here), plus the pinned shared cache. Commit protocol, code and DEV record and obtain independent
review before `stress`. Require same source tree and protocol, reproduction of all sealed DEV
forecasts and agreement with frozen v10 Stress forecasts at 1e−9. Use #863's exact games.

**One run** on Gold (2023–24, 2024–25) and Silver (2025–26). Primary: pooled Stress margin
RMSE minus `joint`, 95% paired week bootstrap, 10,000 draws, seed 535. Claim an improvement
only if the upper limit is strictly negative and win log loss is at most .001 worse, as in #863.
Otherwise retain `joint`. No fallback selection. Report periods, v10, daily, weekly,
#723 controls and hurdles and pooled eight seasons. Run #671 closing diagnostic separately,
last, from sealed forecasts. These cannot change the decision. Only new games can confirm it.
