# LEBRON prior-informed luck-adjusted RAPM (#317)

This implements [spec §3.4–3.5 and §4](lebron-methodology.md#34-prior-informed-rapm) for the LEBRON reference (#46). It produces the LEBRON ratings themselves. The code is `bil.models.lebron.rapm`. A machine-readable summary is in [lebron-rapm-v1.json](lebron-rapm-v1.json). This is the first published summary; it describes build `lebron-rapm-v2`.

**Evidence class.**

| Element | Evidence class |
| --- | --- |
| Joint ridge, +1/−1 design, intercept, α = λ·n/2, the box prior as the shrinkage target | **Documented** (S8, S1, S3) |
| Residual form of the shrinkage | **Inferred** |
| Possession rows, luck variants and their two-fit combination, λ per target column, forward-chaining selection, decay windows, possession-weighted centering | **Original** |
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
4. Center each side to a mean of 0. Descriptive ratings are weighted by the season's own possessions; as-of ratings by the fit window's (decayed) on-court possessions. LEBRON = O + D.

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

**Method: forward-chaining forecasts.**
- Both λ and the half-life are chosen this way. At each monthly cutoff, the model is fit on rows before the cutoff, using each player's pre-game #316 as-of prior at the cutoff.
- It then forecasts the possessions in the next 30 days. Whole dates are held out, hence whole games, and nothing on or after 2023-07-01 is used.
- Held-out games never inform the prior, and appending later seasons cannot change the selection; a test checks this.
- This replaces the issue's "game-grouped CV" (**deviation**). A first version used game-index folds with the same-season descriptive prior. The independent review found two problems with it: the held-out games partly built the shrinkage target, and fold IDs shifted as later seasons were appended. It is recorded in spec §3.4.

**λ.** Each target is scored on its own as-of points.

| Configuration | Fits | Held-out possessions | Selected λ |
| --- | --- | --- | --- |
| `lebron-classic` | Season-to-date, cutoffs in 2005–06 to 2022–23 (2004–05 has no as-of priors) | 2,527,264 | 0.1 for shooter, team, padded and unadjusted |
| `lebron-2026` | Decay window at a provisional 365-day half-life, cutoffs in 2018–19 to 2022–23 | 832,755 | 0.025 for all four |

- Every selected λ is interior to the grid {0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5}.
- The grid was widened from {…, 0.1} after the first version's CV put classic unadjusted at 0.1.
- The curves are flat near the optimum. Classic shooter MSE is 8,164.73 at 0.05, 8,164.12 at 0.1 and 8,165.27 at 0.25. For `2026`, it is 7,528.11 at 0.01, 7,527.05 at 0.025 and 7,527.71 at 0.05.
- **Relation to S8 (Inferred).** S8's loss is possession-weighted over stints of about seven possessions, so equal penalties need λ_stint·n_stints = λ_row·n_rows. An S8 stint λ is therefore about seven times a possession-row λ. On that scale the picks are about 0.7 (classic) and 0.18 (`2026`), at or above the top of S8's grid {0.01, 0.05, 0.1}. This means stronger shrinkage toward the box prior than S8's zero-prior grid implies.

**Half-life (`lebron-2026`).**
- The criterion is possession MSE for unadjusted points in the 30 days after each monthly cutoff, in 2018–19 to 2022–23. There are 832,755 held-out possessions.
- Predictions use variant A's as-of ratings at the cutoff, plus the window's decayed league mean.
- Every half-life is scored with the λ selected at the provisional 365 days, which slightly favours 365. The margins are small: 0.79 (180 days), 1.26 (730) and 3.13 (1460) MSE points above 365.

| Half-life (days) | 180 | **365** | 730 | 1460 | Box prior alone |
| --- | --- | --- | --- | --- | --- |
| MSE | 14,051.95 | **14,051.16** | 14,052.42 | 14,054.29 | 14,059.77 |

The full model improves on the box prior alone at every half-life. This is development-period evidence. #318 runs the preregistered test.

## Output

The build is private and stored under `data/processed/lebron-rapm-v2/`. v1 used the superseded CV.

| File | Contents |
| --- | --- |
| `selection.json` | The λ and half-life tables above |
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
- On a season's opening day, `classic` has no rows. The rating is then the (already centered) prior, and `classic_league_mean` is NaN.
- Appending later games does not change earlier rows (a test checks this). λ and the half-life are fixed in the manifest. A rebuild with more seasons selects them again, from pre-2023 data only, so they do not change.
- Only variants A and N are published as-of, because they are the primary arm and the luck ablation's baseline. #318 rebuilds B and C, and the zero-prior and window ablations, with `fit_window`.
- Play-in games and box-score players with no possession rows have no as-of rows, the same as #316.

## Results

The figures are for the descriptive variant A, over players with 2,000 or more possessions. Ranges cover 2006–07 onward; 2004–06 values are in parentheses, where `2026` has no box prior. The full table is in the JSON summary.

| Statistic | `lebron-classic` | `lebron-2026` |
| --- | --- | --- |
| Weighted RMS, offense | 2.10–2.65 (2.34, 2.57) | 1.51–2.04 (1.41, 1.34) |
| Weighted RMS, defense | 1.69–1.90 (1.80, 1.79) | 0.96–1.17 (1.21, 1.03) |
| r(final, box prior) | 0.971–0.988 (0.977, 0.977) | 0.81–0.87 (no prior) |
| Mean \|final − prior\| | 0.38–0.47 (0.44, 0.46) | 0.76–0.93 (1.34, 1.21) |
| r(A, N), total | 0.991–0.995 (0.995, 0.996) | 0.949–0.977 (0.915, 0.942) |

- **The prior dominates, especially for classic.** With the forecast-selected λ = 0.1, the RAPM residual moves a qualified classic rating by about 0.4–0.5 points per 100. `2026` moves more (0.8–0.9), because its 10-season window holds much more data per player. This is expected when the prior is the shrinkage target, and it matches S1's description of a box-informed RAPM.
- **Caveat on λ and sample size.** α = λ·n/2 grows with the window. Classic λ was selected on season-to-date windows, which average about half a season. Applied to full-season descriptive fits, and to late-season as-of fits, it therefore shrinks harder toward the prior than the selection directly supports. This follows the spec's α = λ·n/2. #381 tested the sensitivity on development data: a fixed α forecasts better for `classic` and only marginally better for `2026` ([lebron-penalty.md](lebron-penalty.md)).
- **The configurations agree.** `lebron-classic` and `lebron-2026` correlate at 0.88–0.92 per season, or 0.68–0.73 in 2004–06. `2026` is narrower, because its box mapping is shrunk and its window pools seasons.
- **Luck adjustment moves ratings only slightly.** A's offense equals B's by construction, since both use the shooter target.
- **As-of vs descriptive.** Each player's last as-of rating of the season correlates 0.996 (classic) and 0.990 (`2026`) with his descriptive rating.
- **As-of output size.** There are 487,737 rows on 3,709 dates. #316 has 487,738 as-of rows; one player has no possession rows. 1,003 opening-day rows have `classic_league_mean` = NaN, because the window is empty.

**Face validity, 2022–26, variant A (offense / defense):**

| Player | `classic` | `2026` |
| --- | --- | --- |
| Jokić | +8.1 to +9.4 / +2.3 to +2.5 | +5.2 to +6.4 / +1.5 to +1.8 |
| Gilgeous-Alexander | +6.1 to +9.1 / +0.6 to +2.4 | +3.4 to +5.4 / +0.3 to +2.7 |
| Curry | +6.1 to +7.4 / −0.8 to −1.4 | +3.7 to +4.8 / −0.2 to +0.6 |
| Gobert | −0.4 to −2.0 / +3.1 to +5.1 | −0.7 to +0.5 / +1.4 to +3.1 |
| Westbrook | 0.0 to −1.9 / −1.0 to −1.7 | −0.5 to −1.6 / −0.5 to −1.2 |

The top classic totals in 2022–23 were Jokić 10.6, Dončić 8.7, Embiid 8.7, Lillard 8.2, Davis 8.1, Butler 7.6, Antetokounmpo 7.1 and Haliburton 7.1.

## Falsification (#317)

On development possessions, the full model forecasts held-out possessions better than the box prior alone, at every half-life: MSE 14,051.2 against 14,059.8 at 365 days. λ was selected on the same 2018–23 cutoffs, so this is development evidence only. The preregistered tests (prior vs zero, window, luck variants and box prior alone) belong to #318.

## Reproduction

```sh
uv run python -m bil.models.lebron.rapm --out data/processed/lebron-rapm-v2 \
    --summary docs/research/lebron-rapm-v1.json
```

- On the Mac mini, selection takes about 30 minutes and the as-of fits about 2 hours. The v2 build ran in one pass.
- An interrupted build resumes per season from its `.partial` staging directory. It refuses to resume a staging directory that was started by different code.
- The manifest records the code's SHA-256 and every constant, with no timestamp. Its own SHA-256 is `7ca98ee337d998f8b56c0e6fe8a8550f8cca555a1dd75a8b18920d196d7c2eb9`.
- A replay of `descriptive.parquet` and `asof-2005-06.parquet` from the recorded selection was byte-identical. A full replay (about 2.5 hours) was not run.
