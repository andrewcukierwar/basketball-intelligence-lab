# DARKO / Daily Plus-Minus (DPM) — Methodology Specification & Unknowns Register (M9.1 / #296)

- **Program:** R2 — Frontier Replications (`M9`, parent issue [#45](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/45), authorized under **ADR-0051** scoped R2 waiver)
- **Primary Reference:** Kostya Medvedovsky, [darko.app/about](https://www.darko.app/about) (DARKO: *Daily Adjusted and Regressed Kalman Optimized*)
- **Strict Replication Rule (ADR-0001 parallel):** Never train, tune, calibrate, or select features against published DARKO/DPM ratings. All parameters are fit strictly on independent historical basketball evidence and future outcomes (`2017–23` development; `2023–25` `gold` and `2025–26` `silver` chronological outer evaluation).

---

## 1. Provenance Matrix (Documented vs. Inferred / Experimental / Original)

| Component | Tag | Specification & Evidence |
| --- | --- | --- |
| **Forward-looking per-100-poss estimand (`DPM`, `O-DPM`, `D-DPM`)** | **Documented** | Estimates a player's expected offensive, defensive, and total net impact per 100 possessions relative to league average (`0.0`) entering their next game. |
| **Per-stat Kalman filter + exponential decay for box-score skills** | **Documented** | Each player's underlying box-score skill vector is treated as a time-varying latent state; each game is a noisy observation weighted by exposure. Separate stat-specific memory/decay parameters reflect different stabilization rates (e.g., 3PT% vs. turnovers/rebounds). |
| **Exact state-space equations ($R_t$, $Q_{\text{day}}$, $Q_{\text{off}}$, $\rho$)** | **Inferred** | Exact proprietary noise/drift matrices and exact observation variance scaling are unpublished. BIL implements an explicit 1D per-stat Gaussian Kalman filter with exposure-scaled observation variance $R_t = r_s / (w_t / w_{\text{ref},s})$, within-season drift $q_{\text{day},s}\Delta d$, offseason variance inflation $q_{\text{off},s}$, and offseason mean reversion $\rho_s$, fit by chronological predictive Gaussian NLL (MLE). |
| **Non-linear aging curves & rookie priors** | **Documented** (concept) / **Inferred** (functional form) | DARKO incorporates non-linear age trajectories and pre-debut priors based on age, draft slot, and height. In BIL M9.3 (`#298`), smooth quadratic age-delta curves are fit strictly chronologically on historical season-to-season transitions using the verified `#217` player age ledger, with chronological league-prior initialization and high initial variance $P_0$ for rookies/unseen players. |
| **Box DPM (Box skills → O/D impact prior)** | **Documented** (concept) / **Experimental** (BIL model comparison) | DARKO maps daily projected box-score skills and context into **O-Box DPM** and **D-Box DPM** using regularized models / gradient-boosted decision trees. BIL M9.4 (`#299`) trains linear ridge and an exposure-weighted gradient-boosted tree model strictly against independent long-term RAPM targets (`#30`/`#168`) and compares them on held-out future outcomes. |
| **On-court / RAPM integration (`Full DPM`)** | **Documented** (concept) / **Inferred** (BIL formulation) | Full DPM blends Box DPM with time-decayed on-court / RAPM-style impact data, naturally increasing on-court weight as career possession exposure grows. BIL M9.4 (`#299`) implements exponentially decayed multi-season prior-informed RAPM centered on the daily Kalman Box DPM prior, paired with explicit posterior uncertainty. |
| **Contextual pre-adjustments (rest, travel, opponent, teammates)** | **Documented** (concept) / **Original** (deferred to R3/R4) | Kept cleanly separated from game-agnostic player DPM ratings (preserving BIL's separation between game-agnostic impact and game-specific conditional forecasts, per `#224`/`#239`). |

---

## 2. Mathematical Specification (BIL M9 Reference Implementation)

### 2.1 Per-Stat Kalman Box-Skill Filter (`bil.models.darko.kalman_skills`)

For each player $i$ and each of the 13 canonical box features $s \in \mathcal{F}$ (`bil.features.box.FEATURES`), maintain latent skill state $(\theta_{i,s,t}, P_{i,s,t})$:

1. **Initialization (rookie / unseen player):**
   $$\theta_{i,s,0} = \mu_{s,\text{prior}}, \qquad P_{i,s,0} = \sigma^2_{s,0}$$
   where $\mu_{s,\text{prior}}$ and $\sigma^2_{s,0}$ are the exposure-weighted mean and between-player variance estimated strictly on pre-evaluation training seasons.

2. **Predict step** across gap $\Delta d = (d_t - d_{t-1})$ days (offseason indicator $I_{\text{off}} = \mathbf{1}[\Delta d > 60]$):
   $$\theta_{i,s,t|t-1} = (1 - \rho_s I_{\text{off}})\theta_{i,s,t-1} + \rho_s I_{\text{off}}\mu_{s,\text{prior}} + \Delta_{\text{age},s}(a_{i,t-1}, a_{i,t})$$
   $$P_{i,s,t|t-1} = P_{i,s,t-1} + q_{\text{day},s}\min(\Delta d, 60) + q_{\text{off},s} I_{\text{off}}$$

3. **Update step** given observed game $t$ with exposure denominator $w_t > 0$ and observed rate $y_t = \text{scale}_s \cdot n_t / w_t$:
   $$R_t = \frac{r_s}{w_t / w_{\text{ref},s}}, \qquad K_t = \frac{P_{i,s,t|t-1}}{P_{i,s,t|t-1} + R_t}$$
   $$\theta_{i,s,t} = \theta_{i,s,t|t-1} + K_t (y_t - \theta_{i,s,t|t-1}), \qquad P_{i,s,t} = (1 - K_t) P_{i,s,t|t-1}$$

4. **Chronological MLE parameter fitting:**
   Parameters $(r_s, q_{\text{day},s}, q_{\text{off},s}, \rho_s)$ are fit strictly on training seasons by minimizing the predictive Gaussian negative log-likelihood:
   $$\mathcal{L}_s = \frac{1}{2 N} \sum_{t} \left[ \log(P_{t|t-1} + R_t) + \frac{(y_t - \theta_{t|t-1})^2}{P_{t|t-1} + R_t} \right]$$

### 2.2 Box DPM & Decayed Prior-Informed On-Court DPM (`bil.models.darko.dpm`)

1. **Box DPM prior:** Map the 13 daily Kalman-projected skills + age + log career exposure + skill uncertainty summary into $(\mu^{\text{off}}_{i,d}, \mu^{\text{def}}_{i,d})$ via models trained strictly on independent long-term RAPM targets (never DARKO labels). Compare ridge and gradient-boosted trees on held-out chronological folds.
2. **Full DPM:** At cutoff date $d$, solve prior-informed ridge RAPM over strictly earlier possessions ($d_p < d$) with exponential recency weight $w_p = 2^{-(d - d_p)/H_{\text{on}}}$ (tested across chronological half-lives vs. EPM's fixed `W2` window):
   $$\hat\beta_d = \arg\min_\beta \left[ (y - X\beta)^T W_d (y - X\beta) + (\beta - \mu_d)^T \Lambda (\beta - \mu_d) \right]$$
   Posterior impact uncertainty is derived from the diagonal precision approximation $(X^T W_d X + \Lambda)^{-1}_{ii}$ combined with the Box DPM prior variance.

---

## 3. Unknowns Register (Never Fabricated)

1. **DARKO feature implementation.** The public methodology describes role, shooting, rebounds, turnovers, assists, steals, blocks, and tracking inputs. Definitions, coverage rules and the full feature generation pipeline remain unspecified.
2. **Rookie prior.** DARKO documents age, draft slot, and height as pre-debut inputs and explicitly excludes NCAA, summer league, and preseason performances. The functional form and variance are unspecified. BIL uses a common high-variance prior and tests a separate NBA-only metadata arm in #307.
3. **Stat and impact model details.** DARKO combines separate exponential-decay and Kalman forecasts with gradient boosting at the stat projection stage. Exact tree hyperparameters and the mapping from stat forecasts to Box DPM remain unspecified. BIL #306 separately tests boosting at the stat projection stage and freezes the BIL #305 boosted *impact* head for comparison. DARKO publishes the on/off shares $n/(n+10{,}000)$ for offense and $n/(n+6{,}000)$ for defense. BIL #308 uses those curves and a separately inferred zero-prior decayed RAPM as the on/off component.
4. **External DARKO diagnostic agreement:** Published DARKO ratings are **not** stored in this repository and are never used for training or selection.

---

## 4. Validation Plan & Falsifiers (`#297`–`#300`)

- **M9.2 / M9.3 (Skills & Aging):** Must beat simple rolling baselines (`season_to_date`, `last_10`) on strictly chronological held-out next-game skill RMSE/NLL and show calibrated uncertainty (higher $P_{t|t-1}$ correlates with larger empirical squared error; standardized residual variance near `1.0`). Retain no-aging transition if aging fails to improve held-out skill loss.
- **M9.4 / M9.5 (DPM vs. EPM):** Evaluate on the exact matched **2023–25 (`gold`, 2,455 regular games)** and **2025–26 (`silver`, `development_exposed`, 1,225 regular games)** cohorts against frozen EPM (`#226`), `Box DPM`, and `team_daily` on possession MSE, team margin RMSE, win log loss, Brier, and calibration slope with game- and week-cluster 95% CIs. Preserve every negative or inconclusive result unchanged.

The [M9 follow-up replay](darko-followup-results.md) records the experimental protocols and results for #306–#309.
