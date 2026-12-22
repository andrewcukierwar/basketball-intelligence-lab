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
