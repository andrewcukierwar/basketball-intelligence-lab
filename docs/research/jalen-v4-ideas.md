# JALEN v4: ten ideas, written before any was tested (#916, #909, #915)

**Date** 2026-12-24 · **Evidence class** Original proposals; the expectations are guesses, not results.

## Goal

1. Player ratings that explain the forecast by themselves. A page should say *why*: shots created, shot making, turnovers, rebounds, free throws, on both ends.
2. Pregame game RMSE that can stand beside the published EPM forecasts.

## What the first two rounds taught

- v10, BIL-Joint, v2 and boosted corrections all end within 0.02 of each other. They share one design: points per possession, spread evenly over ten players, plus a box-score prior. More tuning of that design is not the answer.
- The four-factor test in #917 filtered turnovers, shot chances and free throws separately, each with its own
  box prior, but only as **extras added to** the scalar ratings. It never tried what #916 asks for: pieces with
  their own learning speeds that **add up to and replace** the scalar. That is still open.
- Possession likelihood, realized minutes and rating spread can each fake a gain. Every idea below is judged on games.

## The ten

| # | Idea | Borrowed from | Why it could matter | Test |
| ---: | --- | --- | --- | --- |
| 1 | **Possession as a chain.** Turnover, then shot zone or foul, then make, then rebound, then a second chance. Each player has a rating at each step with its own noise and drift, from his own box events *and* floor results. The steps add up to his rating. | Oliver's *Basketball on Paper*; baseball's run values by plate-appearance outcome | Turnovers, rebounds and shot choice settle in weeks, shooting takes seasons. One scalar forces one speed on all | Component ratings against scalar ratings on future games |
| 2 | **Skill filters, one per stat**, each with its own learning speed, opponent and age effects, then weights to points | Baseball projections (Marcel, ZiPS); EPM's "estimated skills" | Today every box stat fades at the same two speeds | Next-game stat error, then the rebuilt box prior |
| 3 | **Usage has to add to 100%.** When a star sits, his shots go to others at a cost in efficiency | Oliver's skill curves; Hollinger's usage and true shooting | The model gives teammates the same value whoever is out | Games with a high-usage absence |
| 4 | **Train on what should have happened.** Judge and fit the game layer on luck-adjusted margins, then calibrate to real ones | Expected goals in soccer; EPA in football | Shooting luck is about half of a margin's noise. Less noise gives better weights from the same games | Same head, different training target |
| 5 | **Style against style.** Rim pressure against rim protection, offensive against defensive rebounding, turnovers against ball pressure, combined by odds as in log5 | Batter against pitcher | Two teams with equal ratings can match up badly | Products of component ratings from 1 |
| 6 | **Each player drifts at his own speed.** Young players, new roles and returns from injury move fast; veterans slowly; sudden jumps allowed | Volatility models for stocks | One drift speed is too slow for breakouts and too fast for veterans | Drift by age, experience and role change |
| 7 | **Who guarded whom.** Use matchup data for defense instead of splitting credit five ways | Cornerback coverage grades | Defense is the least certain half of every rating | Matchup-based defense prior, 2017-18 on |
| 8 | **Coach and system effects** that follow the coach, separate from players and team | Quarterback and coach splits in football | Team effects earn 1.3 times their current weight on games | Coach effect carried across seasons |
| 9 | **Tired legs by player.** Load over the last week, age, travel and altitude act on the players carrying them | Starting pitcher workload; horse racing | Rest is now one number per team | Load by age and minutes on game residuals |
| 10 | **Play the game many times.** Draw who plays, their minutes and each possession chain | Poker ranges; Monte Carlo pricing | Handles questionable players properly, and gives win chance and spread from one model | Simulated mean and spread against the current head |

## Order

1 first, because 2, 3, 5 and 10 build on it and it is what makes the ratings readable. Then 4, which is cheap and can help any model. Then 2, 6, 3, 5, 7, 8, 9, 10. A breakthrough changes the order.

## Rules

- Design on seasons through 2024-25. No 2025-26 or 2026-27 result chooses anything. EPM and closing lines are yardsticks only.
- Score: T−30 RMSE, luck-adjusted game R², and Hoop Impact Bench's actual-minutes rules from player ratings alone, 2018-19 to 2024-25, walk-forward.
- Every idea gets a line in the results, including the failures.
