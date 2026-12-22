# Protocol: learned minutes in the player stat lines (#837)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Committed before any stat line was scored with new
minutes. Already seen: #792's results, and the minutes error of both #835 arms on these rows. Among players who played, #835's `trees`
minutes had about 5% lower RMSE than v10's in the three latest seasons.

## Question

Do better expected minutes improve the #792 stat lines, 30 minutes before tip?

## Arms

| Arm | Minutes |
| --- | --- |
| `current` | v10's projection, as in #792 |
| `trees` | #835's learned minutes, which allow for a player not appearing and add up to 240 per team |
| `played` | The same trees, inputs and monthly refits, trained only on players who appeared. Not forced to add up to 240 |

#792 scores a line only if the player appears, so `played` matches what is scored. It never sees whether today's player appears. Monthly refits limit
the fitting data; recent-minutes inputs run to the day before the game, as in #835.

## What stays fixed

- The rows, player rates, game forecasts and missing-teammate inputs come from #792's saved file. Only the minutes column changes.
- Each stat keeps the mean and shape #792 chose. Weekly refits rerun under #792's rules.
- New minutes are kept between 1 and 48. A player with no learned minutes keeps the current ones under `played`, and gets 1 minute under
  `trees` if that arm gave the player none.

## Decision

- Choose on 2018-19 to 2022-23. Report 2023-24 to 2025-26 only.
- Main score: CRPS as a share of `current`'s CRPS, averaged over the eight stats, on players who appeared.
- An arm passes if the 99% interval of its change is below zero, its average RMSE change is also below zero, and no single stat is worse with
  a 95% interval above zero. Intervals resample weeks. If both pass, take the lower CRPS.
- `current` must first reproduce #792's saved scores.
- An arm that passes becomes the offline choice for stat lines. Nothing live, sealed or enrolled changes.
