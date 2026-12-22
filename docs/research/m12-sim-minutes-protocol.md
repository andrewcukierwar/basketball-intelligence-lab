# Protocol: learned minutes in the simulator (#839)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Committed before the new version was run. Already seen:
#795's results, and #837's finding that these minutes and lines are better for single stats in every season.

## Question

Do #837's minutes and stat lines improve the simulator's joint player draws without harming its scores?

## Versions

| Version | Minutes and player means | Constants |
| --- | --- | --- |
| `current` | #792 | #795's saved ones |
| `learned` | #837 | refitted with #795's code, on 2021-22 and 2022-23 |

Everything else is the same: rows, team totals, margin, pace, skills, code, random seeds and 1,000 draws a game. Only the `anchored` arm is
compared.

## Decision

- **Decide on 2021-22 and 2022-23.** The constants are fitted there too, for both versions. 2023-24 to 2025-26 is reported once.
- `learned` replaces `current` if both hold on the deciding seasons:
  - CRPS for points + rebounds + assists is lower, with the 95% interval below zero. Intervals resample weeks.
  - Every #795 check that `current` passes there, `learned` passes too.
- If a later-season check that `current` passes then fails, the report says so and the switch is not made.
- `current` must first reproduce #795's saved later-season results.
- Also reported: the other combined stats, single-stat RMSE, minutes error, total and margin scores, range coverage and the home and away
  correlation, which #795 already fails.

## Second attempt, written after the first run and before the second

The first run failed the later-season check on points covariance between top-five teammates (real −1.7, simulated −3.9), so no switch was made.

**Cause:** a wiring mistake in this plan. The simulator divides projected minutes by the chance of playing, so it needs minutes that allow for
absences and add up to 240 a team. #837's `played` minutes already assume the player appears and add up to 262, so absences were counted twice.

**Change:** `learned` now takes #837's `trees` minutes, which allow for absences and add up to 240, with the same new stat lines. Versions,
seeds, constants fitting and the decision rule stay as above. Both attempts are reported. The later seasons have now been seen once for this
question, so the second result is weaker evidence than a first look.

**Correction after review:** the `trees` sums are about 240, not exactly. #837's one-minute floor puts 15% of teams slightly over, at most 243.6.
