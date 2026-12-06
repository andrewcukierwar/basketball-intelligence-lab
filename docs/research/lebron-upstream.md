# LEBRON upstream fixes: development comparison (#382)

#382 reports three defects upstream of the LEBRON RAPM:

1. **Archetype drift between parents.** Role memberships scored under different seasons' parents are pooled and blended by raw archetype index. Also, a player who missed the previous season loses his role prior.
2. **Box-prior ridge.** The ridge's α weakens as the number of rows grows, and α = 0 is allowed on a collinear offense design. Early-season pace, GS% and centering are unsmoothed.
3. **Luck adjustment.** Defending-team opponent shooting is padded with player constants. The published season rates used as p̂ include attempts from possessions the model drops.

The fixes are Experimental builds, described in the roles, box prior and luck notes:
- [lebron-roles.md](lebron-roles.md), "Aligned build"
- [lebron-box-prior.md](lebron-box-prior.md), "Aligned build"
- [lebron-luck-adjustment.md](lebron-luck-adjustment.md), "Team padding and model-row p̂"

This note measures what they change in forecasts. The code is `bil.models.lebron.upstream`, and the results are in [lebron-upstream-v1.json](lebron-upstream-v1.json).

**Evidence class.** **Experimental.** Only development rows (before 2023-07-01) are used, and nothing is selected: every arm and constant was fixed before the run. The #317 reference, its builds and the #318 results are unchanged (project plan rule 3).

**Code retired in #392.** LEBRON v2 consolidated this study's solver, folds and levels into `bil.models.lebron.rapm`, and removed the study module. The commands below run at commit `c4cdc94`, where the code and pinned builds match these results.

## Design

| Item | Value |
| --- | --- |
| Forecasts | #381's design: cutoffs at days 0, 1, 3, 7 and 14, then every 14 days. Every regular-season development possession is scored once against unadjusted points. Variant A ratings are centered on window exposure, and the level is the window mean. |
| Penalties | #317's frozen α = λ·n/2 (`classic` λ 0.1, `2026` λ 0.025), and #381's fixed α = 3,000 |
| Seasons | `classic`: #381's selection and test seasons, 2005–06 to 2022–23 (15 seasons, 2.97 M possessions). `2026`: 2014–15 to 2022–23 (8 seasons, 1.60 M). Also reported: days 0–14, and the 2020–23 seasons (605 k possessions) |
| Priors | `v3` is the frozen box prior, `v4` the aligned build. Each with padding (ii), (i) and (iii). |
| Luck arms | With v3 (ii) priors: the defense fit's target becomes `team_teamx_asof`, or the offense fit's target becomes `shooter_modelrow_asof` |
| Metric | Possession MSE (×100 points), with a game-clustered 95% interval of each paired difference. "Better" or "worse" means the interval excludes 0. |

The box-prior-only arm uses the prior uncentered, as in #381. Its differences between prior sets are reported for completeness. The model arms are the result.

## Results

Paired MSE differences, frozen penalty. Fixed α = 3,000 gives the same verdict in every cell.

| Contrast | `classic` all | `classic` days 0–14 | `classic` 2020–23 | `2026` all | `2026` days 0–14 | `2026` 2020–23 |
| --- | --- | --- | --- | --- | --- | --- |
| Aligned − frozen box prior, (ii) | −0.03 [−0.13, +0.08] | −0.27 [−1.16, +0.63] | −0.17 [−0.44, +0.11] | **+0.23 [+0.11, +0.36] worse** | +0.07 [−0.50, +0.69] | **+0.29 [+0.05, +0.54] worse** |
| Frozen (i) − (ii) | **+1.12 [+0.88, +1.38] worse** | **+3.47 [+2.24, +4.67] worse** | **+1.72 [+1.06, +2.38] worse** | +0.00 [−0.12, +0.13] | **+1.20 [+0.54, +1.80] worse** | −0.12 [−0.29, +0.05] |
| Frozen (iii) − (ii) | **+1.43 [+1.11, +1.75] worse** | **+6.07 [+3.96, +8.13] worse** | **+1.97 [+1.12, +2.80] worse** | +0.08 [−0.10, +0.25] | **+2.50 [+1.51, +3.47] worse** | +0.05 [−0.21, +0.32] |
| Aligned (i) − (ii) | **+1.06 [+0.82, +1.32] worse** | **+3.05 [+1.89, +4.19] worse** | **+1.67 [+1.04, +2.30] worse** | −0.01 [−0.13, +0.11] | **+0.92 [+0.27, +1.51] worse** | **−0.18 [−0.34, −0.03] better** |
| Aligned (iii) − (ii) | **+1.40 [+1.09, +1.72] worse** | **+5.75 [+3.77, +7.71] worse** | **+2.05 [+1.23, +2.84] worse** | −0.09 [−0.28, +0.09] | **+2.38 [+1.44, +3.29] worse** | −0.15 [−0.45, +0.13] |
| Team X − player X (defense target) | −0.01 [−0.13, +0.10] | +0.06 [−0.28, +0.40] | −0.01 [−0.33, +0.32] | −0.09 [−0.26, +0.09] | −0.40 [−0.87, +0.07] | −0.04 [−0.32, +0.26] |
| Model-row − box p̂ (offense target) | **−0.04 [−0.07, −0.02] better** | +0.02 [−0.04, +0.07] | **−0.11 [−0.17, −0.05] better** | −0.02 [−0.06, +0.03] | −0.05 [−0.19, +0.09] | **−0.10 [−0.16, −0.03] better** |

In the table, "(i) − (ii)" is the MSE with padding (i) minus the MSE with (ii). A positive value means role padding (ii) is better.

## Conclusions

- **Alignment: no gain detected, and a small loss for `2026`.**
  - `classic` uses no ridge, so it shows the role changes (re-scoring, lookback and early-season padding) under its one-hot roles. It shows no detectable effect: every interval includes 0, though the days 0–14 interval (±0.9) is not small.
  - `2026` is slightly worse with the aligned build: +0.23 overall and +0.29 in 2020–23. The loss comes from dropping `pts` from the offense ridge, which raises the offense fold RMSE ([lebron-box-prior.md](lebron-box-prior.md)). The first run of this comparison (commit `0666439`) used the same aligned build with `pts` kept and found +0.06 [−0.02, +0.13] for `2026`.
  - The arm bundles four changes, so this null result cannot be pinned on parent drift alone.
- **Falsification: role padding (ii) is not rejected overall, but it leads only early.**
  - **`classic`:** (ii) beats (i) and (iii) in every subset, aligned or not, by 1–2 points overall and 3–6 in the first two weeks.
  - **`2026`:** (ii) beats both in the first two weeks (0.9–2.5 points). Overall it is level. In 2020–23 the sign favors (i): −0.12 [−0.29, +0.05] with the frozen prior and −0.18 [−0.34, −0.03] with the aligned one. That is the direction of #318's 2023–26 finding.
  - So for `2026`, removing parent drift does not rescue (ii) outside the opening weeks. If anything it moves the 2020–23 result toward (i), which is consistent with #318.
- **Team opponent-shooting padding.** A team-level X (about 4,000 attempts) changes forecasts by less than the noise. `2026`'s first two weeks lean better (−0.40 [−0.87, +0.07]) but are inconclusive. The X is one constant fit on all development seasons (not as-of), which matters little for a single scalar per statistic.
- **Model-row p̂.** About 0.1 better in 2020–23 for both configurations, and 0.04 better overall for `classic`. It removes most of the team-dependent level shift. The gain is small but consistent.
- **Status.** None of this changes the reference. If v3 is reopened (a new freeze, as #381 proposed), model-row p̂ is a candidate. The aligned roles and box prior give no measurable gain, and dropping `pts` costs `2026` a little, so neither is recommended for forecasting. Team X is neutral.

## Reproduction

```sh
uv run python -m bil.models.lebron.roles --out data/processed/lebron-roles-v4-aligned --aligned
uv run python -m bil.models.lebron.box_prior --out data/processed/lebron-box-prior-v4-aligned --aligned
uv run python -m bil.models.lebron.luck_sensitivity --out data/processed/lebron-luck-sensitivity-v1
uv run python -m bil.models.lebron.upstream --summary docs/research/lebron-upstream-v1.json
```

| Step | Runtime |
| --- | --- |
| Roles | About 75 s |
| Box prior | About 35 s |
| Luck sensitivity | About 6 s |
| Comparison | About 18–28 minutes (16 forecast runs) |

`upstream.py` pins the box prior and luck sensitivity builds by manifest SHA-256. `box_prior.py` pins the aligned roles build.
