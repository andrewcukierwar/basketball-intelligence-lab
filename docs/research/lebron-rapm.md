# LEBRON prior-informed luck-adjusted RAPM (#317)

This implements [spec §3.4–3.5 and §4](lebron-methodology.md#34-prior-informed-rapm) for the LEBRON reference (#46). It produces the LEBRON ratings themselves. The code is `bil.models.lebron.rapm`. A machine-readable summary is in [lebron-rapm-v1.json](lebron-rapm-v1.json).

**Evidence class.**

| Element | Evidence class |
| --- | --- |
| Joint ridge, +1/−1 design, intercept, α = λ·n/2, the box prior as the shrinkage target | **Documented** (S8, S1, S3) |
| Residual form of the shrinkage | **Inferred** |
| Possession rows, luck variants and their two-fit combination, λ per target column, game-grouped CV, decay windows, exposure-weighted centering | **Original** |
| The λ and half-life grids, and every number below | **Experimental** |

No LEBRON value or EPM output was read or fit. All selection uses data before 2023-07-01.

## Inputs

| Input | Source |
| --- | --- |
| Rows | The 19 canonical seasons' possession rows (`model_row`, 2004–05 to 2025–26, without 2011–12, 2013–14 and 2017–18). They are verified through `season_sources()`'s pilot and row manifests. There are 4,038,031 rows and 2,259 players. |
| Targets | #314 `lebron-luck-v3`, pinned by manifest. Each row has a season-clock and an as-of-clock column for each of shooter, team and shooter-padded, plus unadjusted `model_points`. The luck rows must cover every model row. |
| Priors | #316 `lebron-box-prior-v3`, pinned by manifest. Primary arm (ii), centered: `classic_ii_*` and `2026_ii_*`. A missing prior (no 2026 box mapping in 2004–05 and 2005–06) is 0. |

## Model

For a window of rows with weights w (all 1, or decay weights):

1. Offset each row by its prior: o = Σ_off O_prior − Σ_def D_prior.
2. Fit the ridge on y − o, with y = 100 × the target's points, and α = λ·Σw/2 for both sides.
3. Add the prior back. A player with no rows in the window keeps his prior.
4. Center each side to a mean of 0, weighted by the window's (decayed) on-court possessions. LEBRON = O + D.

**Luck variants (#314).**

| Variant | Fits |
| --- | --- |
| A (primary) | O from the shooter target, D from the team target: two fits |
| B | Shooter only |
| C | Shooter-padded only |
| N | Unadjusted points |

**Windows.**

| Configuration | Rows | Weight |
| --- | --- | --- |
| `lebron-classic` | One season, including playoffs | 1 |
| `lebron-2026` | Up to 3,650 days before the cutoff | 0.5^(age in days / half-life) |

**Scale.** −2.7 per 100 is S1's replacement level (**Documented**). It is recorded in the manifest but not re-derived. Wins Added (optional in #317) is not built.

## Selection (before 2023-07-01)

**λ, by game-grouped 5-fold CV.** Games are assigned to folds by game index. The prior and the season-clock target are used.

| Configuration | Fits | Selected λ |
| --- | --- | --- |
| `lebron-classic` | Single seasons, 2004–05 to 2022–23 | shooter 0.05, team 0.05, padded 0.05, unadjusted 0.1 |
| `lebron-2026` | 10-season windows ending 2018–19 to 2022–23 at a provisional 365-day half-life; only the last season's games are held out | shooter 0.025, team 0.025, padded 0.025, unadjusted 0.05 |

- Every selected λ is interior to the grid {0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5}. An exploratory run on the first grid, which stopped at 0.1, put classic unadjusted at its edge, so the grid was widened before the canonical build.
- The CV curves are flat near the optimum. For example, classic shooter MSE moves from 8,213.9 at 0.025 to 8,213.0 at 0.05 to 8,213.5 at 0.1.
- Since a possession row is about a seventh of S8's stint, these values sit at the low end of S8's stint grid {0.01, 0.05, 0.1}, after conversion (**Inferred**).

**Half-life (`lebron-2026`).**
- The criterion is possession MSE for unadjusted points in the 30 days after each monthly cutoff, in 2018–19 to 2022–23. There are 832,755 held-out possessions.
- Predictions use variant A's as-of ratings at the cutoff, plus the window's decayed league mean.

| Half-life (days) | 180 | **365** | 730 | 1460 | Box prior alone |
| --- | --- | --- | --- | --- | --- |
| MSE | 14,051.99 | **14,051.20** | 14,052.47 | 14,054.35 | 14,059.87 |

The full model improves on the box prior alone at every half-life. This is development-period evidence. #318 runs the preregistered test.

## Output

The build is private and stored under `data/processed/lebron-rapm-v1/`.

| File | Contents |
| --- | --- |
| `selection.json` | The CV and half-life tables above |
| `descriptive.parquet` | One row per player-season. `classic` fits the season; `2026` fits the 10-season window ending with the season, using each player's latest descriptive prior. |
| `asof-<season>.parquet` | One row per player-game from 2005–06, rated before the game date. Each row has `{classic,2026}_{A,N}_{off,def,total}`, the prior, the window's possessions and the league mean. |
| `manifest.json` | Constants, selection, and input and output SHA-256s |

Each descriptive row carries:
- `{classic,2026}_{A,B,C,N,prior}_{off,def,total}`
- `poss_off` and `poss_def`, the player's possessions in that season

**As-of clock.**
- The fit uses rows strictly before the game date: the current season for `classic`, and the decayed window for `2026`. Targets use the as-of luck columns.
- Each player's prior is his latest #316 as-of row of the season, dated on or before the game. These are pre-game priors. Failing that, it is his latest earlier-season descriptive prior.
- Same-date games never see each other.
- On a season's opening day, `classic` has no rows, so the rating is the prior.
- Appending later games does not change earlier rows; a test checks this.
- Only variants A and N are published as-of, because they are the primary arm and the luck ablation's baseline. #318 rebuilds B and C, and the zero-prior and window ablations, with `fit_window`.
- Play-in games and box-score players with no possession rows have no as-of rows, the same as #316.

## Results

The figures are for the descriptive variant A, over players with 2,000 or more possessions, across 19 seasons. The full table is in the JSON summary.

| Statistic | `lebron-classic` | `lebron-2026` |
| --- | --- | --- |
| Weighted SD, offense | 2.15–2.68 | 1.51–2.04 (1.34–1.41 in 2004–06, with no prior) |
| Weighted SD, defense | 1.71–1.96 | 0.96–1.18 (1.03–1.21 in 2004–06) |
| r(final, box prior) | 0.93–0.97 | 0.81–0.87 |
| Mean \|final − prior\| | 0.61–0.75 | 0.76–0.93 |
| r(A, N), total | 0.981–0.988 | 0.959–0.976 |

- **The prior dominates.** The RAPM residual moves a qualified player's rating by about 0.6–0.9 points per 100. This is expected when the prior is the shrinkage target and λ is chosen by CV, and it matches S1's description of a box-informed RAPM.
- **The configurations agree.** `lebron-classic` and `lebron-2026` correlate at 0.90–0.94 per season, or 0.76–0.78 in 2004–06, when `2026` has no prior. `2026` is narrower, because its box mapping is shrunk and its window pools seasons.
- **Luck adjustment moves ratings only slightly.** The (A, N) correlation is 0.98 or higher for classic. A's offense equals B's by construction, since both use the shooter target.
- **As-of vs descriptive.** Each player's last as-of rating of the season correlates 0.993 (classic) and 0.990 (`2026`) with his descriptive rating.
- **As-of output size.** There are 487,737 rows on 3,709 dates. #316 has 487,738 as-of rows; one player has no possession rows.

**Face validity, 2022–26, variant A (offense / defense):**

| Player | `classic` | `2026` |
| --- | --- | --- |
| Jokić | +8.0 to +9.6 / +2.3 to +2.7 | +5.3 to +6.4 / +1.5 to +1.8 |
| Gilgeous-Alexander | +5.8 to +9.1 / +0.6 to +2.6 | +3.5 to +5.4 / +0.3 to +2.7 |
| Curry | +5.9 to +7.3 / −0.8 to −1.4 | +3.7 to +4.9 / −0.2 to +0.6 |
| Gobert | −0.3 to −2.1 / +2.5 to +5.2 | −0.7 to +0.6 / +1.4 to +3.1 |
| Westbrook | −0.2 to −2.3 / −1.0 to −1.8 | −0.4 to −1.6 / −0.5 to −1.2 |

The top classic totals in 2022–23 were Jokić 10.7, Embiid 8.2, Davis 8.1, Dončić 7.8, Lillard 7.7, Butler 7.1 and Antetokounmpo 7.0.

## Falsification (#317)

On development possessions, the full model forecasts held-out possessions better than the box prior alone, at every half-life: MSE 14,051.2 against 14,059.9 at 365 days. The preregistered tests (prior vs zero, window, luck variants and box prior alone) belong to #318.

## Reproduction

```sh
uv run python -m bil.models.lebron.rapm --out data/processed/lebron-rapm-v1 \
    --summary docs/research/lebron-rapm-v1.json
```

- Selection took about 20 minutes on the Mac mini, and the as-of fits about 2.5 hours. The canonical build hit a 2-hour process limit and was resumed.
- An interrupted build resumes per season from its `.partial` staging directory.
- The manifest records the code's SHA-256 and every constant, with no timestamp. Its own SHA-256 is `7008a522f68861284637d737c98ab52229676123fc23f1bb354b3a5d6d03f452`.
- A replay of `descriptive.parquet` and `asof-2005-06.parquet` from the recorded selection was byte-identical. A full replay (about 3 hours) was not run.
