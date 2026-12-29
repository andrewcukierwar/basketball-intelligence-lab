# M15 · Plan for the skills challenger (#1038, with #1031 and #1034)

Delivery 1, the [table of player-games](m15-player-games.md), is built, and [Stage 1](m15-skills-stage1.md) has passed on 27 of 28 skills. The [thin slice](m15-thin-slice.md) found no gain from conditioning. [Stage 2](m15-stage2.md) failed its gate. A [second design](m15-stage2-spm.md) with SPMs on RAPM labels has a competitive prior, but its ratings also trail APEX's. A [third](m15-game-values.md) learned player values from game margins instead and trails too. #1038 stays open for the maintainer; Stage 3 is not built. Evidence class of the design: **Inferred** from [EPM's published method](epm-methodology.md) where it follows it, otherwise **Original**. All results will be **Experimental**.

## Goal

A separate model that predicts a game from its players: estimate each skill of each player, turn skills into a prior for a daily RAPM, then adjust every player to tonight's teammates and opponents before adding up. It shares inputs with APEX, but neither its Kalman filter nor its H2 head.

Fixed rules: no EPM output anywhere in fitting, choosing or tuning (ADR-0001), no market data (ADR-0084), no contact with dunksandthrees.com, and no change to live jobs, frozen baselines or the January 1 trial (#1008). Design decisions are made jointly with Gemini Neon.

## What earlier work says

| Earlier result | What it means here |
|---|---|
| Per-stat projections cut next-game error by 9–13% for shot volume and 6% for assists ([JALEN v4](jalen-v4-results.md)) | Stage 1 can win on its own measure |
| Skill-based priors fitted possessions better, yet games got worse by 0.015 (same study) | Better skills alone may not reach margins. Stage 2 is tested before anything is built on it |
| Ratings that knew every later game would add about 0.06 RMSE at most (same study) | A large step cannot come from static ratings alone. Stage 3 must supply it |
| Opponent context cut RMSE from 15.65 to 15.27 in a weak box model ([#240](skill-rotation-240-results.md)) | Context matters, but that model had no opponent rating, so part of this is ordinary opponent strength |
| Context from naive rolling rotations made that model worse by 0.029 (same study) | Stage 3 trains and forecasts on the same T−30 minutes |

So a **thin slice through all three stages comes early**, before every part is polished.

## Seasons

| Use | Seasons |
|---|---|
| Fit | Always seasons before the one forecast, parameters refitted each summer |
| Choose | 2018–19 to 2020–21 |
| Check | 2021–22 to 2023–24 |
| One locked look | 2024–25 and 2025–26, once, after Stage 3 is frozen. APEX was developed on them, so they flatter the reference |
| Prospective | 2026–27, only after a freeze approved by the maintainer |

## Stage 1 · Estimated skills and daily tracking (#1031)

**1a. One table of player-games.** Each stat is stored as a count, its opportunities and whether it was recorded. "Not recorded" is never a zero.

| Source | From | Live path |
|---|---|---|
| Box scores | 1996–97 | Exists |
| Tracking: touches, passes, contested shots, shots defended at the rim, rebound chances | 2013–14 | **Added** ([delivery 1](m15-player-games.md)) |
| Hustle: deflections, screens, charges, box-outs | 2016–17 | Exists, every morning |
| Shot clock | 2013–14, known for over 99.5% of shots in every season. No skill uses it yet | Exists, every morning |
| Matchups: who was guarded, shots allowed, turnovers forced | 2017–18 | **Added**, in the same fetch |

The daily build stops on a wrong schema and lists missing games in `source_gaps`. Past values were served after the games, so history is **retrospective**.

**1b. One model per stat, 28 in all.** A per-possession rate counts the possessions a player was on the floor.

| Group | Stats and what they are divided by |
|---|---|
| Volume | Twos, threes and free throws attempted, per offensive possession |
| Shooting | Twos, threes and free throws made, per attempt |
| Passing and turnovers | Assists, turnovers, touches, passes, secondary assists and screen assists, per offensive possession |
| Rebounding | Offensive and defensive rebounds per rebound chance, and chances per possession; per possession only, before 2013–14 |
| Defense, box | Steals and fouls per defensive possession; blocks per opposing two |
| Defense, tracking | Rim shots defended per possession, and made per rim shot; contested shots, deflections and box-outs per possession |
| Defense, matchups | Twos and threes made per attempt against him; turnovers forced per matchup possession; usage of the players he guards |

Left out: points, eFG%, TS% and plus-minus, which repeat other stats or belong in Stage 2; charges, which are too rare; drives and potential assists, which exist only as season totals.

Each estimate is made on the distance from the league, so that era, opponent and age are not counted twice:

`skill = lg_now + (Σ w·[n − d·(lg + opp) + d·Δage] + k·(m − lg_now)) / (Σ w·d + k)`

- `n` and `d` are a past game's count and opportunities, `lg` the league rate then, and `opp` how far the opponent's allowed rate was from it. `opp` uses earlier days only and is shrunk to zero.
- League rates of several tracking stats drift, and some jumped at the start of 2026–27 ([delivery 1](m15-player-games.md)). For counts per possession the engine therefore also tries `n` divided by the league rate then, times the rate now, instead of the difference. The choice is registered per kind of stat, not per stat.
- `Δage` moves an old game along the stat's age curve to today's age.
- `m` is the expected value from age, size, position, draft slot and experience. A rookie starts there.
- `w` fades by **days or by possessions**, whichever predicts better. Half-life and `k` come from Differential Evolution.
- `m`, age curves, the season-time curve, half-lives and `k` are refitted each summer from earlier seasons only.
- The loss is binomial for shares of attempts and Poisson for the rest, weighted by opportunities.
- Uncertainty follows the effective sample `(Σ w·d)² / Σ w²·d`, with extra spread measured per stat.

**1c. Test.** Next-game loss against three controls: season to date, our existing skill engine (`m12_skills_v2`), and the decayed box rates inside APEX. A control that lacks a stat is left out for it. Slices: first 60 days, first-year players, players with a new team or role.

**Gate per stat, on 2018–21 only:** the interval from whole-week draws lies below zero against the best control. A stat that fails uses its best control. 2021–24 is then reported and changes nothing. All settings are registered before the run: two clocks per stat and one search each.

## Thin slice

With the box skills only: a linear prior, a weekly prior-centered RAPM, and conditioning of shot volume, shooting and turnovers on tonight's teammates and opponents. It answers one question early: **does player-level conditioning improve margins over the plain sum of the same ratings on 2018–21?** One registered design, not a sweep. It promotes nothing. A flat result is reported and decides where the effort goes next.

## Stage 2 · Prior and daily RAPM

- **Two priors,** offense and defense, fitted from skills to multi-season RAPM. For a forecast in season `s`, both the RAPM labels and the skills paired with them come from seasons before `s`. The defensive prior adds tracking from 2013–14, hustle from 2016–17 and matchups from 2017–18 as each becomes available.
- **Daily RAPM** centered on that prior: `(y − Xβ)ᵀW(y − Xβ) + (β − μ)ᵀΛ(β − μ)`, with recency weights, home court, score state and daily centering. `Λ` is smaller for players whose skills are uncertain.
- Built beside `epm_v2`, whose frozen code is imported and never edited. First test: with its settings it must reproduce `epm_v2`.
- **Comparison (a):** these ratings, APEX's and JALEN's in the *same* small game model with the same T−30 minutes. That isolates the ratings.

## Stage 3 · Game-optimized players (#1034)

1. **Minutes.** `minutes_v2` T−30 projections as they are. A second arm shares out missing players' minutes again under 240, so its effect can be seen alone. Fitting and forecasting use the same projections, never who really played.
2. **Shots are conserved.** Each player's use of possessions (shots, 0.44 of free throws, turnovers) starts from his skill and moves with who else plays. The minutes-weighted total is held at one full team. When a star sits, his possessions therefore go to named teammates, more to those who already carry a load.
3. **A larger load changes efficiency.** The *predicted* change in a player's use moves his shooting and turnovers, with slopes learned per stat from **1996–97 onward**, more than 20 seasons. Realized use never enters, because players shoot more on nights when they shoot well. For the seasons before T−30 projections exist (2016–17), the predicted change comes from which teammates took part and from everyone's *earlier* minutes and use, never from the player's own shots that night. Who took part is known only after those old games, so the slopes are also fitted on 2016–17 onward with T−30 minutes, and the two are compared before the long history is used.
4. **Opponents enter as interactions only:** his rim shots against their rim defense, his threes against their defense of threes, his turnovers against their pressure. Each opponent term is centered, so ordinary defensive strength stays in the opponents' own ratings.
5. **Back to impact.** Tonight's skills give a new prior `μ′`, and the rating moves by the difference: `β_tonight = β + α·(μ′ − μ)`. What RAPM knows beyond the skills, `β − μ`, stays. `α` has one value for teammates and one for opponents, learned from earlier seasons with a starting value of 1. Only `α` needs T−30 lineups, so 2018–19 has two seasons to learn it from. Few seasons for two numbers are acceptable; the slopes do not share that limit.
6. **Add up** to margin, total and win chance in a small walk-forward game model. Rest, home and season type enter once, in the skills or in this model, not in both.

A first draft passed the new prior through the RAPM instead: `β + (XᵀWX + Λ)⁻¹Λ(μ′ − μ)`. That is the exact answer for a changed long-run prior, but it would cancel most of tonight's change for veterans, whose own record outweighs any prior. It is kept as one comparison arm.

Four main arms: no conditioning, teammates only, opponents only, both.

**Comparison (b):** conditioned against static, everything else equal. Reported for margin RMSE, total RMSE and win log loss, alone and blended with APEX H2, against frozen APEX H2 and JALEN v1. Slices fixed now: a star out, two or more regulars out, first 60 days, routine games. For #1034 the error is also split into minutes and efficiency.

## Promotion

This is a new architecture, so it is **Tier 2** under ADR-0145: it must clearly beat APEX H2 on margin RMSE, alone or blended, with the interval below zero, and do no harm on log loss and totals. Neon and I recommend; the maintainer decides. JALEN v1 is a second reference.

## Checks at every stage

- Altering all results after a date leaves every earlier skill, rating and forecast unchanged.
- Synthetic data with known skills, decay and conditioning are recovered.
- All designs tried are counted and reported.
- One timing run comes before any sweep. Tuning uses stored weekly sums; the full daily replay is kept for finalists.

## Deliveries

| # | Pull request | Done when |
|---|---|---|
| 1 | Player-game table, with tracking and matchups in a morning build | Coverage by season, gap check, future-row test. No live job is installed |
| 2 | Skill engine and registered Stage 1 results | Gate table for every stat |
| 3 | Thin slice | Static against conditioned on 2018–21 |
| 4 | Stage 2 | Comparison (a) |
| 5 | Stage 3 | Comparison (b), the four arms, and the #1034 split on star-out games |
| 6 | Freeze and the one locked look | Joint recommendation to the maintainer |

## Main risks

- **Skills improve but margins do not,** as in JALEN v4. The thin slice shows this early.
- **Little matchup history** for the defensive prior: it begins in 2017–18.
- **Conditioning learns opponent strength twice.** Centering and the four arms are there to catch it.
- **2024–26 cannot confirm much,** because the reference was built on it. The real test is prospective.
