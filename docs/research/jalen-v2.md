# JALEN v2: did not pass its locked test (#909, #913, #915, #916)

**Original** model, **Experimental** result. `retrospective_exposed`, `prospective_claim: false`. [Protocol](jalen-v2-protocol.md) · [design record](jalen-v2-design.json) · [locked result](jalen-v2-result.json) · [diagnosis of v1](m14-forensics.md)

## Verdict

**Keep JALEN v1.** On 2025-26, opened once after everything was locked, v2's margin RMSE was 0.008 worse than v1's. The protocol asked for zero or lower. The interval, −0.031 to +0.045, is too wide to say v2 is truly worse, but v2 did not earn a place either. It was not changed and scored again.

The useful result is about lineups: knowing the five starters lowered v2's error by 0.020 in the design seasons and by 0.020 again in 2025-26.

## Locked season, 2025-26 (1,225 games)

| Model | RMSE | Win log loss |
| --- | ---: | ---: |
| v2 with the five who started (hindsight) | 13.846 | 0.5671 |
| **JALEN v1** (`joint_context`) | **13.859** | 0.5695 |
| JALEN v2 | 13.867 | 0.5680 |
| v2, signals only | 13.870 | 0.5686 |
| BIL-Joint | 13.890 | 0.5706 |
| v10 | 13.925 | 0.5723 |

| Difference in RMSE | Estimate | 95% interval | Role |
| --- | ---: | --- | --- |
| v2 − v1 | +0.008 | −0.031 to +0.045 | **Primary** |
| v2 − v10 | −0.059 | −0.123 to −0.004 | Reported |
| v2 − BIL-Joint | −0.024 | −0.077 to +0.027 | Reported |
| v2 − signals only (what talent overlap adds) | −0.003 | −0.021 to +0.014 | Reported |
| v2 with starters − v2 | −0.020 | −0.044 to +0.004 | Reported |
| v2 with starters − v1 | −0.013 | −0.062 to +0.039 | Reported |

v2's win log loss was 0.0015 better than v1's. The rule required both measures, so this does not rescue it.

## Design seasons, 2018-19 to 2024-25 (8,284 games)

These chose the design, so they flatter v2.

| Model | RMSE | Minus v1 |
| --- | ---: | --- |
| v2 with the five who started (hindsight) | 13.172 | −0.035 [−0.054, −0.014] |
| JALEN v2 | 13.192 | −0.015 [−0.030, +0.001] |
| v2, signals only | 13.199 | −0.007 |
| JALEN v1 | 13.207 | — |

Over all eight seasons, mostly design data, v2 is 0.012 better [−0.026, +0.003]. v2 beat v1 in four of the seven design seasons and lost the other three narrowly. Most of the gain came from 2020-21 (−0.049), 2022-23 (−0.041) and 2024-25 (−0.031).

## What this means

- **No tested change was shown to improve on v1.** The best of about 60 variants gained 0.015 in the design seasons, and the locked season did not confirm it.
- **Late lineup news is the best lead.** Its gain was the same size in both samples, although one season alone cannot confirm it. The five came from finished box scores. Announced lineups can still change, so expect somewhat less live (**Inferred**). A tip-off refresh for v1 is built and waits for the maintainer: [tip-off forecasts](m14-tipoff.md).
- **Displayed ratings are too spread out.** Scaling by 0.79, learned on earlier seasons, cut 2025-26 centered net error on HIB's rules from 2.15 to 1.95. That is v2's rating, but v1 shows the same pattern in the [diagnosis](m14-forensics.md). It would change displayed numbers only, not forecasts.
- **No 2026-27 result was analyzed or used.** So this work cannot explain v1's current-season standing, which prompted it.

## Closing line, diagnostic only

[The comparison](jalen-v2-close.json) ran last and chose nothing (ADR-0084). On 2025-26, v1 was 0.063 below the closing line's RMSE [−0.191, +0.069] and v2 0.055 below [−0.188, +0.076]. Neither shows an edge.
