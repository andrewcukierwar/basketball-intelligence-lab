# Protocol for Actual impact, game attribution and win probability added (#794)

Written before any result was computed. Changes after that are listed at the end.
**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Original** design and conventions.
Everything here describes games already played. None of it is a forecast or may feed one.

## Part 1: season Actual impact

- **Fit:** #551's completed-period fit, unchanged: ridge 4,000 on offence and 8,000 on defence, centred on a prior. The
  prior is the v10 weekly xRAPM snapshot from before the season's first game.
- **Raw:** points actually scored on each possession.
- **Luck-adjusted:** the panel's response, where each free throw and three counts as the shooter's expected rate from
  strictly earlier attempts. Two-pointers stay as they fell.
- **Shooting luck** is raw minus luck-adjusted. The fit is linear in the response, so this is exact for every player.
- Outputs: offence, defence and net per 100 possessions, points above average and above replacement, and team totals.
- Seasons: 2016-17 to 2025-26, regular season. Nothing is selected or tuned.

### Checks

1. Raw equals luck-adjusted plus luck for every player, and team totals reconcile, to 1e-6 points.
2. Split each season's games into odd and even halves. Between halves, the change from the prior should correlate more
   for luck-adjusted than for luck. If luck repeats as well as the rest, it is not luck.
3. A fit on one half, applied to the line-ups of the other half, predicts raw game margins. Both versions should beat the
   prior alone, and luck-adjusted should do no worse than raw.
4. Halving and doubling the prior strength: rank correlation of net impact, reported.

## Part 2: points attribution within a game

Each possession has a running value, `e`: the points its offence can still expect. The position is worth
`margin ± (e − v0/2)`, where `v0` is an average possession. An average possession changes it by nothing. Changes are
credited event by event, so they add up to the final margin.

| Event | Change in `e` | Offence half | Defence half |
| --- | --- | --- | --- |
| Shot taken (quality) | expected value of that shot − `e` | shooter | the five defenders equally |
| Shot result (making) | result − expected | shooter, all of it | if blocked, the blocker gets half |
| Rebound | new value − value of the loose ball | rebounder, or the five | rebounder, or the five |
| Turnover | −`e` | player who lost it; all of it if no steal | stealer, or whoever drew the charge |
| Foul with free throws | value of the trip − `e` | player fouled | fouler |
| Free throw | result − league rate | shooter, all of it | |
| Period ran out | −`e` | the five | the five |

- On an assisted basket the passer takes a third of the shooter's quality and making credit.
- **Shot quality** is the league's make rate by distance and shot value (and corner for threes) in the **previous**
  season. It ignores the shooter, the defender and the shot clock, none of which it can see fairly.
- Free-throw rate, rebound rates and possession values also come from the previous season.
- Making therefore mixes skill and luck. The season fit above is what separates them.
- **Unallocated:** period boundaries, possessions the reviewed stream does not resolve, and technical free throws with no
  named fouler. It is always shown.

## Part 3: win probability added

- The win model is #796's selected `possession` arm with its weekly coefficients. Games before its first fit (400 games)
  use that first fit, which is allowed because this is retrospective.
- Within a possession the win probability is interpolated between scoring nothing and scoring two, using `e`. A shot's
  expected value uses its own make rate and point value.
- The change at each event is credited by the same table. Time passing between events goes to a separate `clock` bucket,
  and the pregame edge to a `pregame` bucket. Neither belongs to a player.
- Home credits − away credits + buckets = the result − 0.5, exactly.

## Checks for parts 2 and 3

1. Points reconcile to the final margin and win probability to the result, for every game, to 1e-9.
2. Shot quality is calibrated: in each season and tenth of shots, expected and actual points differ by at most 0.05.
3. Quality per shot repeats between odd and even games more than making per shot, for players with 200 shots in each half.
4. Unallocated points average under one point per game in absolute value.
5. Season sums of game credits are compared with raw Actual impact for players with 1,000 possessions. Reported only.

## Separation from forecasts

- Season records are #551's `RetrospectiveValue`. Game records are a new type. `ensure_pregame_eligible` refuses both.
- A test walks every module in `src/bil` and fails if anything outside the descriptive modules imports these.
- Every output file carries `do_not_use_as_pregame_feature`.

## Changes after the first run and its review

The first run's checks were seen before these changes. Every change fixes an error; no threshold moved.

- Free throws and technical fouls now follow the source's own labels. The first version guessed them from names and the
  clock, which could charge a technical to the wrong player and gave extra credit after flagrant fouls.
- A trip that keeps the ball (flagrant, clear path, take foul) keeps the possession's value.
- Win probability is interpolated between scores two points apart, so three-shot trips cannot leave the 0–1 range.
- Leftover value counts as `expired` only when the period ended. Otherwise it is `unresolved`.
- Season check 3 now fits on the first half of the season by date and predicts the second. Odd and even games shared
  shooters' earlier attempts, so that version was not truly held out. The odd-even correlation in check 2 still shares
  them and is described that way.
- Players missing from a half's fit now keep their prior. Before, they counted as average.
- The final margin is checked against the recorded result, not only against the events.
- Output fields and files start with `postgame_`, which the existing forecast guard refuses. Team totals are saved.
