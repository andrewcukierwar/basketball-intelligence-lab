# Anchored game and player simulator (#795)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Nothing is promoted, installed or
enrolled.

**Result:** scores and player lines now come from one simulation that agrees with the calibrated heads and balances in
every draw. It passes seven of eight checks set in advance. **It fails the home and away correlation check** on later
seasons, narrowly.

Rules and changes: [protocol](m12-anchored-sim-protocol.md). Code: `src/bil/models/m12_anchored_sim.py` and
`src/bil/evaluation/m12_anchored.py`. No market line is used.

**Update (#839):** with [learned minutes](m12-sim-minutes.md), points + rebounds + assists CRPS improves by about 3%. That is now the offline version;
the results below are the original ones.

## Checks, on 3,680 games from 2023-24 to 2025-26

Constants were fitted on 2021-22 and 2022-23. The test ran at 1,000 draws a game. It ran twice: the second run follows the
review fixes below, and no check changed its result.

| Check | Needed | Got | |
| --- | --- | --- | --- |
| Accounting | no failed draw | none in 11 million | pass |
| Total against #791 | within 0.25 points; RMSE +0.05 at most | −0.09; 18.214 → 18.233 | pass |
| Margin against v10 | same | −0.00; 13.706 → 13.694 | pass |
| Home and away correlation | within 0.05 | real 0.276, simulated 0.335 | **fail** |
| Top-five points covariance | same sign, within 1.5 | real −1.53, simulated −2.04 | pass |
| 80% ranges | hold 77–83% | total 81.3%, margin 80.4% | pass |
| Player means | RMSE no more than 1% above #792 | worst +0.1% | pass |
| Points + rebounds + assists | better than unrelated stats | −0.030 CRPS | pass |
| Speed | a season at 1,000 draws a game in 5 minutes, one core | 32 seconds | pass |

The real correlation fell after development, from 0.340 to 0.276, and the simulator kept the old value:

| Season | Real | Simulated |
| --- | ---: | ---: |
| 2023-24 | 0.274 | 0.340 |
| 2024-25 | 0.268 | 0.331 |
| 2025-26 | 0.284 | 0.335 |

## The issue's targets were wrong

They came from 40 games. Across full seasons the home and away correlation is about 0.28–0.34, not 0.45, and points
errors for two of a team's top five covary about −1.5 to −1.8, not +9.0. Teammates share a limited number of shots.

## What made margins too wide before

- **Leads shrink (Inferred).** If every possession were independent, margins would be far wider than real ones. The fit
  gives back 21% of an unexpected lead in the next quarter. This was fitted to final scores only; quarter scores were not
  checked.
- **Fast games are less efficient.** A drag on shooting is needed or totals are too wide. The fitted drag is somewhat
  stronger than the measured one, because it also makes up for noise elsewhere.

## Player means

RMSE on players who played, 2023-24 to 2025-26:

| Stat | #792 line | Simulator |
| --- | ---: | ---: |
| Assists | 1.817 | 1.817 |
| Blocks | 0.731 | 0.732 |
| Threes | 1.225 | 1.226 |
| Personal fouls | 1.319 | 1.317 |
| Points | 5.950 | 5.936 |
| Rebounds | 2.500 | 2.502 |
| Steals | 0.914 | 0.914 |
| Turnovers | 1.154 | 1.155 |

Making players add up to the team total costs nothing. Points improve slightly.

## Combined stats

This is what single-stat lines cannot give. "Unrelated" shuffles the same draws, so only the link between stats changes.
"Should be" is the chance the draws give their own range.

| Total | CRPS, unrelated | CRPS, joint | Change | 80% range, unrelated (should be) | 80% range, joint (should be) |
| --- | ---: | ---: | --- | --- | --- |
| Points + assists | 3.5256 | 3.5203 | −0.0054 [−0.0059, −0.0048] | 80.5% (84.3%) | 82.3% (84.4%) |
| Points + rebounds | 3.8963 | 3.8818 | −0.0145 [−0.0158, −0.0133] | 77.2% (83.9%) | 81.2% (83.9%) |
| Points + rebounds + assists | 4.2704 | 4.2406 | −0.0298 [−0.0318, −0.0279] | 74.5% (83.6%) | 80.0% (83.5%) |
| Rebounds + assists | 1.8352 | 1.8303 | −0.0050 [−0.0055, −0.0045] | 81.6% (86.5%) | 84.3% (86.4%) |
| Steals + blocks | 0.6062 | 0.6060 | −0.0002 [−0.0003, −0.0001] | 93.0% (94.0%) | 93.2% (93.9%) |
| Points of a team's top two scorers | 6.3545 | 6.3419 | −0.0127 [−0.0184, −0.0067] | 82.2% (81.6%) | 80.2% (81.7%) |

Joint draws help, but **combined ranges are still too narrow** by about 2–4 points.

## Minutes and links between teammates

| Covariance of errors | Real | `anchored` | `no_shared` | `no_script` |
| --- | --- | ---: | ---: | ---: |
| Minutes, two of the top five | +9.14 [+8.16, +10.33] | +9.09 | +9.64 | +6.39 |
| Minutes, top five and the rest | −6.32 [−7.34, −5.52] | −7.12 | −7.32 | −6.49 |
| Points, two of the top five | −1.53 [−1.90, −1.16] | −2.04 | −1.98 | −2.32 |
| Points, top five and the rest | −2.54 [−2.75, −2.34] | −2.48 | −2.52 | −2.38 |
| Rebounds, two of the top five | +0.02 [−0.03, +0.07] | +0.10 | −0.03 | +0.05 |

- Average minutes match today's projection T to 0.32 minutes a player.
- On development, top-five players lost minutes as margins grew, from +1.3 within 5 points to −4.0 beyond 30. Real games
  went from +1.2 to −4.5.
- Dropping the blowout script (`no_script`) makes regulars' minutes less linked than they are. It barely changes scores.
- **`no_shared` matches the later-season correlation better** (0.270) because lead reversion alone links the scores. Its margin
  and win scores are slightly worse (log loss 0.5831 against 0.5809).

## Correction after review

An independent review of the first run found three errors. All were fixed, then the fit and test were rerun:

- Free throws could go to players who had not been fouled, so some player lines were impossible. A trip now belongs to
  one player and an and-one to whoever made the basket, and every draw is checked for it.
- "Covariances" were average products that ignored the average error. They are now centred.
- Real and simulated correlations used slightly different formulas.

## Limits

- Every season had been seen in earlier work.
- Player errors have grown smaller since development, so simulated spreads are about 2% too large for points and 7%
  too large for fouls on later seasons.
- There is no lineup by minute. Minutes always allow a legal rotation, but which five share the floor is not drawn, so
  an assist can go to a teammate who might not have been on court. The #567 lineup sampler was not used.
- Bench minutes depend on the final margin, not the margin entering the fourth quarter.
- Overtime is slightly too common: 5.3% against 4.7%.
- Rebounds credited to the team, team turnovers and technical free throws are not modelled separately.
- The four parts of a possession use the box-score rule (0.44 trips per free throw), not play-by-play.

## Reproduce

```sh
python -m bil.evaluation.m12_anchored inputs --cache <shared.pkl> --data <data> --panel <panel-cache-v2> \
  --darko <#812 output> --rows <#792 rows.npz> --lines <#792 output> --totals <#791 output> --output <inputs.npz>
python -m bil.evaluation.m12_anchored fit --inputs <inputs.npz> --output <constants.json>
python -m bil.evaluation.m12_anchored score --inputs <inputs.npz> --constants <constants.json> --output <dir> --period stress
```

Inputs SHA-256 `db4b62d0621278563b491d5bd7219706da70c66d13263c6338632d4c21209f1e`; constants `9b4724bb565294aa3d0ace5b22d0e1e3ef54f397eb08c5083e9102e6f8128bcc`.
