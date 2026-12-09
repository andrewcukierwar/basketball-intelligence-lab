# LEBRON role-padded box prior (#316)

This implements [spec §3.2 and §4](lebron-methodology.md#32-box-prior) for the LEBRON reference (#46). The code is `bil.models.lebron.box_prior`. A machine-readable summary is in [lebron-box-prior-v1.json](lebron-box-prior-v1.json).

**Evidence class.**

| Element | Evidence class |
| --- | --- |
| The boxPIPM coefficients and S7's X values | **Documented** |
| Per-archetype X fitted by S7's rest-of-season criterion | **Inferred** |
| Archetype μ | **Inferred** |
| Points rebuilt from padded shooting | **Inferred** |
| Per-36 rates at league pace | **Inferred** |
| GS% source, X mixing, the `lebron-2026` ridge, centering and dated parents | **Original** |
| Team adjustment | **Experimental** |
| Every number below | **Experimental** |

No LEBRON value or EPM output was read or fit.

## Inputs

| Input | Source |
| --- | --- |
| Box counts: 2-point, 3-point and FT makes and attempts, AST, TRB, STL, BLK, TOV, PF | Pinned box logs (`BOX_PINS`). Regular season and playoffs, the same games as #315. |
| Possessions | Box `poss`, the team's possessions while the player is on court. League possessions per 48 come to about 93–101. |
| Games started | The pilot's opening lineups (period 1, first stint, clock at zero), as DARKO's `_observed_starters` does. GS% counts only games whose starters are known, about 98% of them. |
| Roles | #315 `lebron-roles-v3`, pinned by manifest SHA-256. `lebron-classic` uses the classic roles (one-hot when descriptive, the padded mix when as-of). `lebron-2026` uses the archetype probabilities. |
| Targets | #28's `issue-28-v1` independent RAPM labels, pinned by manifest. Players with at least 250 possessions per side are used, as in #30 and DARKO M9.4. |

## Padding

For each player and window: padded = (count + X·μ) / (denominator + X).
- **Per-possession rates** (2PA, 3PA, FTA, AST, TRB, STL, BLK, TOV, PF): the denominator is possessions.
- **Percentages** (2P%, 3P%, FT%): the denominator is attempts.
- **Points** are rebuilt as 2·2PA·2P% + 3·3PA·3P% + FTA·FT%.
- **Per-36 inputs** are the per-possession rates times the league's possessions per 36 player-minutes.

| Variant | X | μ |
| --- | --- | --- |
| (ii) primary | Per archetype and statistic, fitted on the parent's ended seasons (*s*−3 to *s*−1, as #315). 2004–05 uses an in-sample parent fit on itself, as #315 does. | Archetype |
| (i) | S7's league-wide values | Archetype |
| (iii) | S7's league-wide values | League |
| (iv) | Unpadded | — |

With mixed membership, μ = Σ p_k μ_k and X = Σ p_k X_k.

**Fitting X for (ii).**
- The criterion is S7's rest-of-season prediction. The rows are player-game cutoffs in the parent's seasons.
- For archetype k, X minimizes Σ m_k · E · (R/E − (C + X·μ_k)/(D + X))². Here C and D are the counts and denominator before the cutoff, R and E are those from the cutoff to season end, and m_k is the descriptive membership.
- X is searched on a 61-point log grid from 1 to 30,000.

**What the fitted X values show.**
- They are mostly larger than S7's single league values. For 2018–19, the median over archetypes is 189 (2PA) against S7's 68, and 577 (3P%, classic roles) against 243. This is to be expected: padding toward an archetype mean needs less individual evidence than padding toward the league.
- 78 of 5,472 fitted values sit at a grid edge. These are mostly 3P% for big archetypes, where padding fully to the archetype rate is the fitted optimum.

**What each clock uses for μ and league rates.**
- **Descriptive:** μ_k is the same season's membership-weighted ratio of sums.
- **As-of, before each game:**
  - μ_k uses the previous season's totals, weighted by descriptive roles, plus this season's earlier games, weighted by each player's latest as-of membership.
  - League rates, pace, GS% and team ratings also come only from earlier games.
  - Before a player's first known start, GS% falls back to the league share of appearances that are starts.

Each as-of date's μ_k and league μ (`config = 'league'`, `archetype = -1`) are written to `asof_mu.parquet`. Descriptive μ_k, the league μ and the fitted X are in `parents.json`.

## Box mappings

**`lebron-classic`** applies S5's boxPIPM coefficients (spec §3.2 table) to GS%² and the per-36 inputs. The coefficients are not refit.

**`lebron-2026`** fits a ridge regression for each side, weighted by the target possessions, on standardized inputs:

| Side | Inputs |
| --- | --- |
| Offense | points, 2PA, 3PA, FTA, AST, TOV, TRB, 2P%, 3P%, FT%, GS%² |
| Defense | STL, BLK, TRB, PF, GS%² |

The ridge penalty was chosen on DARKO M9.4's development folds, scoring seasons 2021–22 and 2022–23. Each fold trains on the contiguous origin that closes the previous season.
- Offense chose α = 0, which is OLS. The surface is flat: 1.2942 at α = 0 against 1.2943 at α = 0.1.
- Defense chose α = 100.

**Dated parents.** Each output season *s* uses the fit at the latest extended-reference origin that closes season *s*−1 or earlier:

| Output seasons | Origin |
| --- | --- |
| 2004–05, 2005–06 | None, because no earlier target origin exists. These seasons have no `lebron-2026` prior. |
| 2006–07, 2007–08 | `extended@2006-06-21` and `extended@2007-06-15` |
| 2008–09 to 2015–16 | `extended@2008-06-18`. The protocol has no origins for 2008–14. |
| 2016–17 | `extended@2016-06-20` |
| 2018–19 | `extended@2017-06-13`. No origin closes 2017–18. |
| 2019–20 to 2022–23 | The extended origin that closes the previous season |
| 2023–24 onward | `extended@2023-06-13`, fit before 2023-07-01 |

**Why the extended reference.** The extended reference covers 2005–08 and 2015–23. The contiguous reference starts in 2018. Production parents use the extended reference because only it gives pre-2018 output seasons a dated fit. The development folds use contiguous origins so that the scores are comparable with DARKO M9.4.

**Early parents are weak.** The 2006–07 parent fits offense by OLS (α = 0) on 401 rows from a single season.

The penalties were chosen using 2021–23 targets and are then applied to the earlier dated parents. This counts as a development-period selection under §7, with the same label as DARKO's.

In particular, the 2021–22 and 2022–23 `lebron-2026` priors are not out-of-sample for α: their own labels chose it. If #317 or #318 tunes λ or a half-life on those seasons, this applies there too. The practical effect is small: the offense surface is flat, and for defense, α = 10 and α = 100 differ by 0.0006.

**Centering and ablations.**
- Every box value is re-centered to a possession-weighted mean of 0. This applies per side, per season (or as-of date) and per arm.
  - On an as-of season's opening day, no current-season possessions exist yet. Centering then covers only that day's players, weighted by their previous-season possessions, or equally if none of them played last season. Who plays later in the season is never used.
  - The uncentered values are kept in `*_raw` columns.
  - The team adjustment exists only for centered values. #318 ablates centering on the unadjusted arm.
- For the primary arm, `*_team` adds a BPM-style team adjustment, with no 1.2 multiplier. Each team's players are shifted equally so that 5 × their minute-weighted mean equals the team's net rating per 100 relative to the league, for that side.

## Output

The build is private and stored under `data/processed/lebron-box-prior-v3/`.

| File | Contents |
| --- | --- |
| `descriptive.parquet` | One row per player-season for the 19 canonical seasons |
| `asof.parquet` | One row per player-game from 2005–06: 487,738 rows, each from earlier games only |
| `asof_mu.parquet` | Each as-of date's μ_k |
| `parents.json` | Fitted X, descriptive μ_k, the ridge fits and the fold report |

Rows in the two main files carry:
- `{classic,2026}_{ii,i,iii,iv}_{off,def}`, plus `_raw`, and `_team` for (ii)
- GS%
- the primary arm's 14 inputs (`*_ii_in_*`)

Play-in games have no rows, so consumers carry the latest prior forward for them.

## Results

### Development folds (DARKO M9.4 format)

The table shows possession-weighted RMSE against the season's evaluation-origin RAPM label, followed by the correlation r. Predictions are re-centered within each season.

| Arm | 2021–22 off / def / total RMSE | r off / def / total | 2022–23 off / def / total RMSE | r off / def / total |
| --- | --- | --- | --- | --- |
| Zero prior | 1.786 / 1.173 / 2.291 | — | 1.759 / 1.106 / 2.226 | — |
| `2026` (ii) | 1.356 / 1.091 / **1.799** | 0.61 / 0.32 / 0.59 | 1.230 / 1.051 / **1.696** | 0.68 / 0.29 / 0.62 |
| `2026` (i) | 1.351 / 1.090 / 1.800 | 0.61 / 0.32 / 0.59 | 1.237 / 1.050 / 1.704 | 0.67 / 0.30 / 0.62 |
| `2026` (iii) | 1.351 / 1.090 / 1.798 | 0.61 / 0.32 / 0.59 | 1.241 / 1.049 / 1.710 | 0.66 / 0.30 / 0.61 |
| `2026` (iv) | 1.359 / 1.092 / 1.803 | 0.60 / 0.30 / 0.58 | 1.237 / 1.050 / 1.703 | 0.67 / 0.29 / 0.62 |
| `classic` (ii) | 1.827 / 1.681 / 2.396 | 0.57 / 0.33 / 0.54 | 2.045 / 1.696 / 2.520 | 0.60 / 0.31 / 0.58 |
| `classic` (i) | 1.863 / 1.706 / 2.435 | 0.59 / 0.34 / 0.56 | 2.076 / 1.724 / 2.579 | 0.62 / 0.32 / 0.59 |
| `classic` (iii) | 1.933 / 1.681 / 2.444 | 0.58 / 0.34 / 0.57 | 2.126 / 1.705 / 2.599 | 0.61 / 0.32 / 0.59 |
| `classic` (iv) | 2.029 / 1.755 / 2.644 | 0.59 / 0.34 / 0.55 | 2.223 / 1.772 / 2.785 | 0.64 / 0.32 / 0.60 |

**Reading the table.**
- **`lebron-2026` vs the zero prior.** It beats the zero prior on every side, with a total RMSE of 1.70–1.80 against 2.23–2.29. That is close to DARKO M9.4's ridge Box DPM, though the RAPM inputs and labels differ.
- **Classic boxPIPM ranks players about as well**, with total r of 0.54–0.60.
- **Classic boxPIPM's RMSE is worse than a zero prior.** Its spread is much wider than the shrunk RAPM labels: the weighted SD is 2.1–2.7 for offense and 1.7–1.9 for defense. This is the documented method on a different RAPM scale, so it is reported, not refit.
- **Padding barely matters for these season-level labels.** All four `2026` variants are within 0.015 RMSE of each other. For classic, unpadded (iv) has the best offensive correlation but the worst RMSE.
- **The padding test belongs to #318.** These labels only cover players with at least 250 possessions, so most of padding's effect falls outside them. #318 tests padding where it matters, as-of and early in seasons.

### Magnitudes and agreement (descriptive, 19 seasons)

The figures below are possession-weighted SDs of the centered values, followed by the uncentered mean (the "shift").

| Arm | SD | Shift |
| --- | --- | --- |
| Classic (ii) offense | 2.11–2.71 | +0.1 to +3.7 |
| Classic (ii) defense | 1.67–1.86 | +0.2 to +0.7 |
| `2026` (ii) offense | 1.21–1.83 | up to +1.0 |
| `2026` (ii) defense | 0.26–0.49 | up to +0.1 |

- **Classic offense shift.** Scoring has risen since the boxPIPM fit, so the intercept is stale and the offense shift grows with the era. Centering removes it. #318 ablates centering.
- **Team adjustment.** It moves values by 0.18–0.38 (classic offense) up to 0.41–0.61 (`2026` defense). Box-only defense explains little of team defense.
- **Agreement for players with 2,000 or more possessions:**

  | Pair | Correlation |
  | --- | --- |
  | (ii) and (iii), classic | 0.990 or higher |
  | (ii) and (iii), `2026` | 0.965 or higher |
  | (ii) and (iv), classic offense | 0.969–0.985 |
  | Classic (ii) and `2026` (ii), offense | 0.89–0.96 |
  | Classic (ii) and `2026` (ii), defense | 0.85–0.89 |

- **As-of vs descriptive.** The as-of prior at each player's last game correlates with the descriptive value at 0.997 or higher for `classic`. For `2026` it is 0.995 or higher, except 2006–07 offense (0.984), its first as-of season.

**Face validity, 2022–25, primary arm (offense / defense):**
- **Jokić:** classic about +8.5 / +2.5; `2026` about +4.3 / +0.6.
- **Curry:** classic about +6.6 / −1.3; `2026` about +2.9 / −0.2.
- **Gobert:** classic about −1.1 / +4.2; `2026` about +0.1 / +0.6.
- **LeBron:** classic about +4.7 / −0.2; `2026` about +2.2 / 0.0.

## Falsification (#316)

The #318 test is role padding against league padding: (ii) against (iii). On season-level labels for qualified players, (ii) and (iii) differ by less than 0.02 RMSE, so this build provides no evidence either way. Out of sample, and as-of, is where padding should matter. Per the issue, the reference keeps role padding regardless, and #318 reports the result.

## Reproduction

```sh
uv run python -m bil.models.lebron.box_prior --out data/processed/lebron-box-prior-v3 \
    --summary docs/research/lebron-box-prior-v1.json
```

- The build takes about 30 seconds.
- A full replay produced a byte-identical manifest.
- The manifest records the code's SHA-256 and every constant, with no timestamp. Its own SHA-256 is `4977940dcdb150739cdfea03f75be621fb08d3d485ca4c3fab666c83b37a4225`.

## Aligned build (#382, Experimental)

`--aligned` reads the aligned roles build (`lebron-roles-v4-aligned`) and changes four things:

- **One centroid basis.** The (ii) X fit pools the parent window's seasons as re-scored under parent *s*. The as-of μ_k adds the previous season, also re-scored under parent *s*.
- **Ridge scaling and collinearity.**
  - Possession weights sum to 1, so α no longer weakens as rows grow. With mean-1 weights, a fixed α = 100 shrinks 25% at N = 401 and 2.3% at N = 4,315.
  - The grid is 1e-5 to 1 and excludes 0.
  - The offense ridge drops `pts`, which is rebuilt from the shooting inputs beside it. With `pts` in, the folds chose the grid's lower edge (1e-5, effectively OLS), and fg2% and ft% kept #382's negative weights (−0.43, −0.17).
- **Padded pace and GS%.** Early in an as-of season, per-36 pace and the league GS% are padded toward the previous season, with 7,200 player-minutes and 300 appearances.
- **Centering.** Centering adds 20,000 pseudo-possessions, spread over the players seen so far by their previous-season possessions. On the second day, the season's debutants are no longer centered on opening night's players alone.

These constants are **Original** and were not tuned.

```sh
uv run python -m bil.models.lebron.box_prior --out data/processed/lebron-box-prior-v4-aligned --aligned
```

- **Selected α (sum-1 units).**
  - Offense picks 0.01, an interior value; defense picks 0.1 (about 430 in mean-1 units, stronger than v3's 100).
  - For 2025–26, every offense shooting-percentage weight is now positive (fg2% +0.26, fg3% +0.11, ft% +0.13).
  - The price: `2026` (ii) offense fold RMSE is 1.38 and 1.29, against v3's 1.36 and 1.23. Without `pts`, the box offense fits the targets slightly worse.
- **`2026` defensive prior SD.** The possession-weighted SD (#316's `weighted_sd`) is 0.41–0.42, against v3's 0.44–0.45. The stronger defensive α accounts for part of the drop. #382's gap to the published boxDLEBRON's 1.00 is not caused by α scaling: the defensive targets are only weakly predictable from box inputs.
- **Manifest.** SHA-256 `b6e0586b447ada6665708075694c18ad015a74fc250689bdec83bb1bf66eac00`.
- **Reference.** The reference keeps v3. [lebron-upstream.md](lebron-upstream.md) has the development comparison.

## Smoothed candidate (#392, Experimental, not promoted)

#392 asked for two of #382's changes to be tested in isolation on the v3 roles. A candidate would be promoted to `lebron-box-prior-v4` only if it strictly beat v3 on development folds.

- **Early-season smoothing.** Per-36 pace, GS% and centering are padded early in the season (`PER36_PAD_MINUTES`, `GS_PAD_APPEARANCES`, `CENTER_PAD_POSS`), as in the aligned build, but without re-scoring.
- **A non-collinear `2026` offense ridge.** The ridge keeps `pts` and the attempts and drops `fg2_pct`, `fg3_pct` and `ft_pct`, since `pts` and the attempts already carry them. It keeps the reference mean-1 weights and α grid. `pts` is never dropped, and weights are never normalized to sum 1.

```sh
uv run python -m bil.models.lebron.box_prior --out data/processed/lebron-box-prior-v4-smoothed --smoothed
uv run python -m bil.models.lebron.rapm --compare-prior data/processed/lebron-box-prior-v4-smoothed \
    8dd6cbfa0947bd2d6e000f4b6a8ee37958522f923a11ec087c7f4bebdda07ec4 \
    --summary docs/research/lebron-box-prior-v4-check.json
```

**Descriptive folds (2021–23).** The candidate ridge again selects α = 0 for offense and 100 for defense. Offense RMSE is slightly worse than v3's: 1.361 and 1.238, against 1.356 and 1.230. The `classic` folds are unchanged, because smoothing only affects the as-of clock.

**Development forecasts.** The check uses v2's forecast design: variant A with model-row p̂, fixed α, and the recent level. Each prior gets its own (α, level) selected on #381's selection seasons, and both get α = 3,000 with `recent:30` for `classic` and `recent:90` for `2026`. The table shows candidate minus v3 possession MSE with game-clustered 95% intervals. Results are in [lebron-box-prior-v4-check.json](lebron-box-prior-v4-check.json).

| Subset | `classic` | `2026` |
| --- | --- | --- |
| All development folds | **−0.09 [−0.15, −0.03] better** | −0.05 [−0.12, +0.03] |
| Days 0–14 | **−1.02 [−1.69, −0.35] better** | +0.26 [−0.09, +0.62] |
| Test seasons 2020–23 | −0.11 [−0.25, +0.04] | +0.07 [−0.03, +0.18] |

**Decision.** Not promoted. The candidate does not beat v3 for `2026` in any subset, and for `classic` it does not beat v3 on the held-out test seasons. v2 keeps `lebron-box-prior-v3`. The `classic` early-season gain comes from smoothing alone. It is a candidate for a later, separately validated change.

**Smoothing alone (#395).** `--smoothing-only` (built at commit `771fb66`, not kept at HEAD because `bpm-freeze-v2` hashes this module) keeps this early-season smoothing with the default ridge. It was not promoted: `classic` reproduces the cells above exactly, and `2026` is inconclusive everywhere. See [lebron-v2-followups.md](lebron-v2-followups.md).
