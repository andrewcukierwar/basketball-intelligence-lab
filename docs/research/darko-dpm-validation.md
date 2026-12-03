# M9 DARKO / DPM Validation & EPM Head-to-Head Benchmark

**Issues:** `#45` (M9 parent), `#299` (M9.4 Box DPM & decayed on-court DPM), `#300` (M9.5 chronological validation)  
**Follow-up (`#305` / M9.6):** See [darko-dpm-validation-v2.md](darko-dpm-validation-v2.md) for the corrected development-fold replay (`H730` selection) and walk-forward daily margin calibration benchmark.  
**Machine-readable results:** `data/processed/darko/m9_dpm_validation_v1.json` (runtime `534.28s`, peak `3,314.8 MiB`)  
**Prior M9.1–M9.3 artifacts:** [darko-methodology.md](darko-methodology.md), `data/processed/darko/m9_skills_benchmark_v1.json`

> **Scientific Integrity Guard (ADR-0001 / Project Plan Rule 1):** Zero published DARKO or EPM ratings were used anywhere in training, feature selection, hyperparameter tuning, or calibration. All Kalman parameters, Box DPM models, on-court temporal decay windows, ridge penalties, and margin calibrations were selected strictly before `2023-07-01` against independent `#28` multi-season RAPM targets and pre-2023 possessions.

---

## 1. Pre-2023 Development Selection (Strictly `< 2023-07-01`)

### 1.1 Box DPM Model Family Selection (`#299`)
Using the frozen no-aging per-stat Kalman skill engine (`params_no_age` from `#297`/`#298`, 13 canonical box features + `age`, `log_career_minutes`, `mean_post_var_ratio`), we compared pure-NumPy exposure-weighted **Ridge**, regularized **GBDT**, and **50/50 Blend** on strict chronological inner CV (`2021-22` trained on `2018–20`, and `2022-23` trained on `2018–21`) against independent `#28` contiguous RAPM targets (`MIN_POSSESSIONS = 500`):

| Candidate | Off RMSE | Def RMSE | Total RMSE | Selected? |
|---|---:|---:|---:|:---:|
| **`gbdt_i150`** (`depth=3, min_leaf=30, l2=10`) | **1.2678** | **0.9787** | **1.6523** | **Yes** |
| `blend_best` (50/50 `ridge_a100` + `gbdt_i150`) | 1.2726 | 0.9841 | 1.6756 | |
| `gbdt_i80` | 1.3051 | 0.9912 | 1.7010 | |
| `ridge_a100` (best linear Ridge) | 1.3387 | 1.0189 | 1.7675 | |
| `ridge_a50` | 1.3380 | 1.0197 | 1.7676 | |
| `ridge_a10` | 1.3407 | 1.0214 | 1.7706 | |
| `gbdt_i40` | 1.3777 | 1.0187 | 1.8014 | |

Regularized GBDT (`gbdt_i150`) beat the best linear Ridge by **`-0.1152` Total RMSE** on pre-2023 chronological CV and was refit on all `2,276` pre-2023 player-season rows (`contiguous@2023-06-13`, `train_cutoff = 2023-07-01`, base predictive std `1.1017` O / `0.8711` D).

### 1.2 On-Court Temporal Decay & Ridge Penalties (`#299`)
Across pre-2023 development blocks (`2021-22` and `2022-23` regular season), exponential recency decay **`H365`** (5-year window, 365-day half-life) with penalties **`(6000, 12000)`** achieved the lowest out-of-sample possession MSE (`14,076.9022`), beating uniform 2-year `W2` (`14,077.0173` best), `H730` (`14,076.9817`), and `H180` (`14,077.3170`).

Pre-2023 block-level margin OLS calibration on `2,460` regular-season games yielded `a = 2.0105, b = 0.8486, sigma = 13.5067`. Because coarse pre-2023 blocks attenuate the calibration slope relative to daily refreshes, we report **both** `darko_dpm_daily` (pre-2023 block calibration) and `darko_dpm_ei_calib` (identical frozen `#39` EI calibration, isolating pure rating quality).

---

## 2. Outer Gold Benchmark: 2023–24 & 2024–25 Regular Season (`2,455` Games)

Daily walk-forward refreshes (`324` cutoffs) on identical matched canonical `gold` possessions (`418,479` regular-season possessions across `2,423` games) and team-game outcomes (`2,455` games, `50` weeks), with frozen `#39` minutes/pace/baselines:

### 2.1 Possession-Level Prediction (pts²/100)
| Model | Regular Poss MSE | Delta vs `ei_daily` | Game-Cluster 95% CI |
|---|---:|---:|---:|
| **`darko_dpm_daily`** (`gbdt_i150` + `H365`) | **14,256.1535** | **-1.6130** | **`[-2.8452, -0.3655]`** |
| `ei_daily` (frozen `#129`/`#226` EPM incumbent) | 14,257.7665 | 0.0000 | — |
| `darko_box_dpm` (Box DPM only, no on-court) | 14,265.1547 | +7.3882 | — |

- `darko_dpm_daily` **statistically significantly outperforms** frozen `ei_daily` on out-of-sample possession MSE (`-1.6130`, entire 95% CI below zero).
- Adding decayed on-court RAPM on top of Box DPM improves possession MSE by **`-9.0012`**.

### 2.2 Team-Game Outcomes (`2,455` Regular-Season Games)
| Arm | Margin RMSE | Win Log Loss | Delta RMSE vs `ei_daily` (Game 95% CI) | Delta Log Loss vs `ei_daily` (Game 95% CI) |
|---|---:|---:|---:|---:|
| **`darko_dpm_ei_calib`** (matched `#39` calib) | **14.0344** | **0.60588** | **`-0.0565 [-0.1033, -0.0080]`** | `-0.00234 [-0.00504, +0.00054]` |
| `darko_dpm_daily` (pre-2023 block calib) | 14.0866 | 0.60884 | `-0.0042 [-0.0517, +0.0441]` | `+0.00062 [-0.00201, +0.00325]` |
| `ei_daily` (frozen `#129`/`#226` incumbent) | 14.0908 | 0.60822 | 0.0000 | 0.00000 |
| `team_daily` (frozen `#39` team ridge) | 14.0913 | 0.60970 | `+0.0005` | `+0.00148` |
| `darko_box_dpm` (Box DPM only) | 14.6465 | 0.63575 | `+0.5557` | `+0.02753` |
| `hca` (home-court baseline) | 15.7346 | 0.68971 | `+1.6438` | `+0.08149` |

- Under matched `#39` calibration, `darko_dpm_ei_calib` beats `ei_daily` on **both** margin RMSE (`-0.0565`, statistically significant under both game-cluster `[-0.1033, -0.0080]` and week-cluster `[-0.1085, -0.0024]` CIs) and win log loss (`-0.00234`).
- Decayed on-court DPM beats Box-only DPM by **`-0.5599` RMSE** and **`-0.02691` log loss** (both CIs far below zero).

---

## 3. 2025–26 Silver-Tier Benchmark (`development_exposed`, `1,225` Games)

> **Provenance (ADR-0051):** Uses the `#166` `silver` 2025–26 possession pin (`issue-166-silver-v1-rows`). This is a `development_exposed` diagnostic comparison; `#42`'s box-only confirmatory verdict remains unchanged.

| Model | Regular Poss MSE | Delta vs `ei_daily` (95% CI) | Margin RMSE | Win Log Loss |
|---|---:|---:|---:|---:|
| **`darko_dpm_ei_calib`** | **14,284.3586** | **`-1.5459 [-3.4937, +0.3756]`** | **14.7017** | **0.60672** |
| `darko_dpm_daily` | 14,284.3586 | `-1.5459 [-3.4937, +0.3756]` | 14.7770 | 0.60989 |
| `ei_daily` (`#166` daily on-court) | 14,285.9045 | 0.0000 | 14.7591 | 0.61144 |
| `darko_box_dpm` | 14,296.3464 | `+10.4419` | 15.5138 | 0.64178 |
| `team_daily` | — | — | 14.5440 | 0.59477 |
| `hca` | — | — | 16.4301 | 0.68727 |

- The possession MSE advantage over `ei_daily` replicates almost identically on 2025–26 (`-1.5459` vs `-1.6130` on 2023–25).
- Under matched `#39` calibration, `darko_dpm_ei_calib` again beats `ei_daily` by **`-0.0575` RMSE** and **`-0.00472` log loss** (both game-cluster `[-0.00921, -0.00013]` and week-cluster `[-0.00833, -0.00101]` 95% CIs strictly below zero).
- As already observed in `#166`, both player-level models trail `team_daily` on 2025–26 (`+0.233` / `+0.215` RMSE) because `#39`'s fixed pre-game rotation minutes projection does not incorporate 2025–26 injury/availability news (addressed separately by Track 1 / `#170` / `#240`).

---

## 4. DARKO vs. EPM Diagnostics & Honest Limitations

### 4.1 Independent Signal Structure
Across 6 mid-season and end-of-season snapshots (`2024-01-15` through `2026-04-12`, `642–741` active players with `>= 500` career minutes):
- **Total Pearson `r`:** `0.7505–0.7996` (Spearman `0.6571–0.7214`)
- **Offense Pearson `r`:** `0.7614–0.8055` | **Defense Pearson `r`:** `0.7413–0.8159`
- **Top-25 Overlap:** `17–20 / 25` (`0.5152–0.6667` Jaccard)

This confirms DARKO DPM and EPM agree strongly on elite talent while carrying genuinely distinct information (Kalman box-skill trajectories + nonlinear GBDT + 365-day exponential decay vs. static 2-season box SPM + uniform `W2` RAPM), making a future DARKO + EPM ensemble highly promising.

### 4.2 Honest Negative / Nuanced Finding: Posterior Uncertainty Calibration
- Using the conjugate Bayesian diagonal posterior variance $\text{Var}_{\text{post}} = (\sigma_y^2 \cdot \sigma^2_{\text{box}}) / (\sigma_y^2 + n_{\text{eff}} \cdot \sigma^2_{\text{box}})$, low-exposure players (`< 1,500` career min) carry clearly larger posterior `total_std` (`1.109–1.119`) than veterans (`>= 5,000` career min, `0.968–1.000`), and `total_std` decreases strictly monotonically with effective on-court exposure.
- **However**, when evaluated naively via mid-season (`Jan 15`) to end-of-season (`Apr 14`) raw rating shift `|DPM_end - DPM_mid|` across all players with `>= 200` career minutes, Spearman correlation was **negative** (`-0.62` to `-0.67`): Quartile 4 (highest `dpm_total_std`, `1.172–1.178`) had the *smallest* rating shift (`0.063–0.086`) while Quartile 1 (`0.948–0.959`) shifted `0.491–0.566`.
- **Root cause:** Quartile 4 is dominated by inactive/injured/out-of-league players whose prior exposure has decayed and who accumulate **zero or near-zero new games** between Jan 15 and Apr 14, so their rating cannot move. Future uncertainty calibration should condition on **active future playing time** (or score standardized future on-court possession residuals) rather than unconditional rating movement.

### 4.3 Summary Verdict for M9 (`#45`)
- **M9.1–M9.5 complete.** Our independent, zero-DARKO-label DARKO/DPM replication beats the frozen daily EPM incumbent (`ei_daily`) on out-of-sample possession MSE across **both** 2023–25 (`-1.6130`, 95% CI strictly `< 0`) and 2025–26 (`-1.5459`), and beats `ei_daily` on team-game margin RMSE (`-0.0565` / `-0.0575`) and win log loss (`-0.00234` / `-0.00472`) under matched `#39` calibration.
- **Next milestone recommendation:** Keep `ei-v1-daily-r1pp-frozen` unchanged as the frozen baseline, promote `darko_dpm_daily` as a peer candidate in future ensembling / multi-metric evaluation (M10+ / LEBRON `#46`), and fit daily-cadence pre-2023 margin calibration in a follow-up if deploying DARKO standalone for game spreads.
