# Player values from game margins (#1038)

**Correcting the label-based prior with game margins does not beat APEX's ratings, and adds nothing to them.** On 3,943 games of 2021–24 the ratings miss margins by 0.101 more than APEX's [+0.047, +0.151], where at most 0.02 was allowed. The blend gains nothing: +0.001 [−0.004, +0.006], where a gain of 0.02 was needed. Evidence: **Experimental**, retrospective, **Original** design. [Registered](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1038#issuecomment-8202204842) before any margin was used, scored once. No EPM output or market data was used. 2024–25 onward stays closed, and the January 1 trial is untouched.

The [second design](m15-stage2-spm.md) had a prior that was good on possessions but poor on games. This test asked whether games themselves can repair it.

## Model

Home margin = home court + rest + size × prior + corrections to the prior's 24 feature weights + the players' own values + noise. It is one linear Gaussian model, updated after each day. Corrections and values start at zero and fade back to it, so a player without evidence keeps his prior. Minutes are always those known before the game.

- **M**, which decides: around the prior.
- **MP**, secondary: around the second design's daily ratings, so possessions and margins both count.

## Result

Margin RMSE against APEX's ratings, in the same small game model with the same T−30 minutes. Negative is better. 95% intervals from draws of whole weeks.

| | 2021–24, 3,943 games | 2018–21, 3,619 games | Both |
|---|---|---|---|
| APEX's ratings, RMSE | 13.339 | 13.154 | 13.251 |
| Prior alone | +0.292 [+0.196, +0.385] | +0.256 [+0.179, +0.334] | +0.275 |
| **M: prior and margins** | **+0.101 [+0.047, +0.151]** | +0.074 [+0.024, +0.120] | +0.088 |
| Second design: prior and possessions | +0.050 [+0.004, +0.096] | +0.043 [+0.000, +0.086] | +0.046 |
| MP: prior, possessions and margins | +0.045 [+0.006, +0.084] | +0.016 [−0.024, +0.055] | +0.031 |
| M blended with APEX | +0.001 [−0.004, +0.006] | +0.000 [−0.005, +0.005] | +0.001 |
| MP blended with APEX | +0.001 [−0.013, +0.014] | −0.008 [−0.019, +0.002] | −0.004 |

- **M fails both routes.** It is worse than APEX in all six seasons, and in the first 60 days as well as later.
- **Margins do teach.** They remove about two thirds of the prior's gap to APEX. Possessions remove more, about five sixths.
- **Margins on top of possessions add little:** MP is 0.015 better than the second design [−0.045, +0.015].
- **Spread is right.** The real margin moves by 1.01 per point of M's forecasts [0.97, 1.07], against 1.07 [1.02, 1.13] for APEX's.
- Learning from real instead of projected minutes, a diagnostic, was no better: +0.095 on both windows.

Claude and GPT-6.3 Astra agree: M fails, MP is not promising by the registered bars, and nothing is adopted.

## Settings

Tuned on the model's own forecasts of 2009–10 to 2017–18. All eight settings finished inside their grids.

| | M | MP |
|---|---|---|
| Spread of player values, points per 48 minutes | 2.0 | 1.0 |
| Their half-life, days | 1,600 | 400 |
| Spread of feature corrections, points | 0.2 | 0.2 |
| Their half-life, days | 1,600 | 1,600 |
| RMSE without both, then tuned | 12.321 → 12.048 | 12.051 → 12.023 |

Player values do nearly all the work. With them, the feature corrections gain 0.002 to 0.003.

On 2016–18 alone, MP's settings were no better than the model without player values or feature corrections (squared error 159.8 against 159.2). The registered rule used all nine seasons, so this did not change the choice.

## What we learned

- Neither possessions nor margins move this prior past APEX. Five rating systems built in different ways now sit within 0.10 of each other, and none tested here adds to APEX in a blend.
- More evidence about the *same past games* is therefore unlikely to be what is missing (**Inferred**).

## Proposed next hypothesis: a prior that looks ahead

**Not registered and not started; the maintainer decides.** All priors so far say what a player's stats were *worth in the same seasons*. None forecasts how he will *change*.

- **Idea.** Boosted trees predict a player's future impact *relative to his present prior*, from today's skills, age, experience, size, draft slot, role, a change of team, and how certain his skills are. Labels come only from possessions after the skills, in windows that ended before the forecast. The daily RAPM stays as it is.
- **Why this one.** An [earlier study](jalen-v4-results.md) found that ratings which knew every later game would gain about 0.06, mostly in the first 60 days. Perfect teammate conditioning would have gained at most 0.013 in the [thin slice](m15-thin-slice.md), and [lineup interactions](m12-lineup-embeddings-issue-646.md) were about zero on possessions. These are estimates from single studies, not hard limits, but they rank this idea above Stage 3 conditioning.
- **Test.** Two by two: linear or trees, same-window or future labels. This separates the gain from trees from the gain from looking ahead.
- **Stop rule, before any game of 2018–24 is opened.** The full version must improve the second design by at least 0.02 margin RMSE on the T−30 games of 2016–18, and in both seasons.
- **Main risk.** Future labels are noisy and exist only for players who stayed in the league. Trees could learn who keeps his job, not who gets better. Shrinkage by playing time and players who drop out must be handled in the registration.
- **Honest size.** Even a full success would probably be a few hundredths. It would have to recover 0.05 just to match APEX.

## Limits

- The first design was scored on 2018–21 and the second on both windows, so these games are not fresh. APEX was developed on 2018–24, which favors it.
- Before 2016–17 the expected minutes come from the team's last ten games, and skills lag by one game. That affects tuning and the early history that the model carries forward, but not the minutes with which either window was scored.

## Checks

- The filter equals a direct Gaussian solution on small cases, to 1e-8.
- Shuffling every result from a day on left that day's and all earlier forecasts and ratings unchanged.
- Astra reviewed the design (five blocking points) and the code (two) before any margin was used. One mattered: a traded player's side could have come from the team he then played for. Sides now come from the T−30 table, as in the score.

## Run it

```sh
python scripts/m15_game_values.py {lists,centers,tune,values,games} UPSTREAM JALEN SKILLS SECOND OUT
```

`tune` and `values` take `--arm M` or `MP`; `values` also takes `"M actual"`. About 12 minutes, mostly `centers`. `games` refuses to run twice.
