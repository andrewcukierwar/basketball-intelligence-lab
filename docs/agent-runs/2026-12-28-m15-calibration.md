# M15 · Candidate calibration and rotation drift (#1005, #1006)

Branch feat/m15-rotation-calibration from 4306207c. Ran scripts/m15_rotation_calibration.sql in a fresh DuckDB session at repo root using extract_statements and fetchall for each statement. Only season ends 2022–24 in the archived development build, before the #1000 replay. No fits or changes to APEX. Prior-season play and start classifiers fit separately on all training candidates. Start is unconditional.

The key, probability, team minutes and five-starter checks passed for 7,886 sides. Candidate play labels use positive box minutes. Start labels come from #670. All in-pool starters played. Eighteen starters outside the pool (all regular season) are excluded from candidate metrics. The minutes metric includes omitted players at zero forecast.

| Phase | Candidates | Target | Mean forecast | Observed | Brier | Weighted absolute gap |
|---|---:|---|---:|---:|---:|---:|
| Regular | 163,283 | Play | 47.86% | 47.76% | .05138 | 0.67 pp |
| Regular | 163,283 | Start | 22.92% | 22.59% | .02743 | 0.76 pp |
| Playoffs | 11,543 | Play | 46.11% | 45.92% | .05851 | 1.70 pp |
| Playoffs | 11,543 | Start | 21.95% | 21.92% | .01695 | 0.91 pp |

Gap averages absolute differences by season and ten equal-width probability bins weighted by candidate counts. Likely nonparticipants contribute. These are descriptive measurements on exposed data.

Start exceeded play in 5,340 rows, including 304 by over five percentage points and 50 by over 20. In 181 team-games expected starts differed from five by more than one. Setting both probabilities to their midpoint only where reversed reduced pooled play and start Brier scores by 0.0000137 and 0.0000158 respectively. Individual targets worsened in some seasons. The pairwise fix cannot guarantee five starters, eligibility, joint lineup feasibility or better game predictions. Keep defaults pending an independently evaluated joint model.

Mean misallocated minutes per regular-season side in April were 35.36, 34.33 and 32.94 by season, versus 31.43, 29.51 and 29.51 outside April after each team's first ten games. First ten averaged 30.43, 31.61 and 30.75. Investigate availability and end-of-season rotation changes before attributing this difference to the calendar. No inference about causal effects or adoption.
