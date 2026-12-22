# Protocol: refit the simulator's constants every season (#841)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Committed before the refitted simulator was run.
**Already seen:** #795 and #839 on every season, including the real home and away correlation of 0.274, 0.268 and 0.284 from 2023-24 to 2025-26.
The drop after 2022-23 is why this is being tried, so a pass here shows the refit works as intended. It is not fresh evidence.

## Versions

| Version | Constants |
| --- | --- |
| `fixed` | #839's, fitted on 2021-22 and 2022-23 |
| `refit` | the same fitting code, run on the two seasons before the one being simulated |

Only 2024-25 and 2025-26 are compared, because both versions use the same constants for 2023-24. Everything else is the same: #839's inputs,
code, random seeds and 1,000 draws a game. There is one refit rule and nothing is tuned.

## Decision

`refit` replaces `fixed` if all of these hold on 2024-25 and 2025-26 together:

- The simulated home and away correlation is within 0.05 of the real one.
- Every other #795 check that `fixed` passes, `refit` passes too.
- CRPS for total, margin and points + rebounds + assists is not worse with a 95% interval above zero. Intervals resample weeks.

Each season is also reported on its own, including failures. There are no spare seasons to confirm the result, so the live trial or a later
sealed test has to do that.
