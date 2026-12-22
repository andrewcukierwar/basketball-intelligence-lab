# Protocol: Bayesian corrections to v10 from lines, results, or both (#786)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Committed and reviewed before any arm was scored. Rules:
[contract](m12-market-aware-contract.md), ADR-0093. Already seen: v10's and the closing line's accuracy, and everything in the
[#785 report](m12-implied-ratings.md). In particular, v10's gap to the market is known to last from game to game, and neither forecast is
known to be closer.

## Question

Do earlier closing lines improve v10's next forecast **beyond what earlier results already give**?

## Model

Every team has two hidden numbers:

| | Meaning | Seen in results | Seen in lines |
| --- | --- | --- | --- |
| Lean | how far v10 is off on this team | yes, with a lot of noise | yes, with a little noise |
| Taste | a lasting market view that never reaches the scoreboard | no | yes |

Only lean moves the forecast, so a market habit that results do not support is learned as taste. Yesterday's estimate is
today's starting point.

- **Partial pooling and fading:** both numbers are pulled toward zero and fade with a half-life of 10, 30 or 90 days. They reset each season.
- **Roster changes:** a team loses the share of its history equal to the share of minutes going to new players.
- **Known absences:** v10 already counts them, so the added lineup-news effect starts at zero with a tight prior (SD 0.1).
- **Home bias:** results and lines each get a small one (SD 0.5).
- **Correlated errors:** a line can carry late news that also shows in the result. The two surprises share a correlation of 0.1.
- **Noise:** 13 points for a result, 2 for a line. A missing line is skipped.

## Arms

| Arm | Learns from |
| --- | --- |
| v10 | nothing |
| `results` | earlier results |
| `market` | earlier lines |
| `joint` | both |

All three arms choose from the same 24 settings of lean size, half-life and taste size. Taste does nothing for `results`, so it has 12
distinct ones. With no lines, `joint` is exactly `results`, so any difference between them comes from the lines. Each week it uses the one with the smallest squared error on every earlier
game. The first 200 games use the smallest lean. `market` never updates its ratings from results, but its setting is chosen on them, as is
true of every arm.

**Timing.** Past results and lines are taken in once, at 6:00 a.m. Eastern. The forecast itself is made 30 minutes before the listed start, as v10's
is, and uses v10's forecast and lineup at that moment. No price for the game being forecast, or for any later or same-day game, is an input. Margins move by the correction, and
win probability moves by the same amount in units of 13 points.

## Tests

On 2021-22 and 2022-23, margin RMSE with 95% intervals from resampling weeks. Later seasons are reported only.

1. **Main:** `joint` minus `results`. Lines add information if the interval is below zero and log loss is no worse, both unrounded.
2. **Usefulness:** `joint` minus v10, on the same rule.

Also reported: each arm against v10; whether corrections are the right size (slope 1) and ranges hold; games with lineup news of 4 points or more, or a team giving
10% of its minutes to new players; and the paired results again with these changes, none of which can replace the main version:

- surprise correlation 0 and 0.2; line noise 1 and 4;
- no home bias; no roster reset;
- one in five lines removed at random;
- half-life fixed at 10 and at 90 days.

## Decision

A pass on test 1 supports lines as an information source; a pass on both also carries `joint` to #788 as a leading arm. A fail is a result: the arms
still go to #788 as they are, with no retuning. Nothing here can change Pure, Frontier, v10 or the trial. One run; aggregates only.
