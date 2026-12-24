# When to lock in a fantasy score (#927)

**Original** method, **Experimental** result, `retrospective_exposed`. Code: `bil.evaluation.lock_in`. The site uses its fitted numbers, `src/bil/site/lockin.json`.

## The rule

In a Lock-In league one game a week counts for each starter. A finished game can be locked until the player's next tip-off, and is gone after it. Without a lock the team's last game counts, as zero if the player missed it (**Documented**, Sleeper's help pages).

So a score is worth locking when it beats what the games left should bring. That value is worked out backward from the last game. It needs three things:

- **The mean.** The projected line (`bil.live.outlook`) in the league's scoring.
- **The spread.** The variance of a single game is 49.9 + 2.63 × the mean, with a longer tail upward. A player who averages 30 has a standard deviation of 11.
- **The chance of playing.** 91% after playing the team's last game, 87% on the second night in a row, 49% after missing one game, 27% after two to four, 8% after five or more.

## Test

Every Monday from the fourth week of a season, players were projected from what was known that morning. The 130 best who had played their team's last game stand for a ten-team league. Spread and chances for the test come from 2019-20 to 2022-23; the weeks scored are from 2023-24 to 2025-26. The site's own numbers are fitted on all seven seasons.

| Rule | Points per player and week |
| --- | --- |
| Best game in hindsight | 36.87 |
| **Lock when the score beats the value of waiting** | **33.29** |
| Lock anything above the player's projected average | 33.14 |
| Never lock | 25.20 |

- Our rule beat the simple one by 0.14 ± 0.05 points (standard error over 8,580 weeks, counted as independent), in each of the three seasons. The gain comes from weeks of four games (+0.27 ± 0.08). With two games it is nothing.
- So locking at all matters far more than the exact threshold.
- The value expected on Monday, 32.62, was 0.67 too low.

## Limits

- Offensive rebounds are not in the test's scoring. The league scores them a quarter point.
- The projection does not change with the opponent, except in today's game.
- A day-to-day tag counts as a 50% chance of playing the next game. That is a guess: the injury reports we hold rarely keep a questionable tag to the end. A player tagged Out misses the next game; of 2,585 such cases this season, none played.
- The rule aims for the most points, not for the best chance to win a matchup.
- Pickups were not tested against past leagues. They use the same values in the best legal lineup.

## Reproduce

```sh
.venv/bin/python -m bil.evaluation.lock_in --season <night>/season --darko <plus2 darko run> --output <new folder>
```

It takes about 20 seconds. The weeks have no outside rating in them and no 2026-27 game.
