# Current PULSE Kalman filter: synthetic recovery gate (#360)

**Status: the gate failed on criterion 3.** Spec §3.7 says #360 stops before any full-history fit and reports; there is no silent fallback. No real-data θ fit, rolling prior or Current PULSE build has been run.
**Specification:** [pulse-methodology.md](pulse-methodology.md) §3.6–§3.7.
**Results:** [pulse-kalman-gate-v1.json](pulse-kalman-gate-v1.json), from `scripts/pulse_kalman_gate.py` at commit `92d59fb`, seed 2023, 933 s.

## What was built

`bil.models.pulse.kalman` contains three filters with one drift and entry model:

| Filter | Covariance | Updates | Role |
| --- | --- | --- | --- |
| `diag_filter` | Diagonal | Sequential scalar updates; drift applied lazily (identical to per-date drift for a diagonal P) | θ MLE (§3.6) and the `kalman-diag` arm |
| `dense_filter` | Full, every player | Sequential scalar updates | Reference only |
| `block_filter` | Dense over the 250-canonical-day active cohort, with eviction and capped re-entry | All observations of a game absorbed jointly | `current_pulse` |

- **Joint absorption.** With independent observation noise, absorbing a game's observations jointly gives exactly the sequential posterior and log-likelihood. Criterion 1 confirms this numerically (1.8e-13). Joint absorption turns rank-1 updates into matrix products, so a block pass over the synthetic panel takes 11 s. This is an implementation choice (Original), not a method change.
- **`fit_theta`:** L-BFGS-B on log θ with forward differences (step 1e-3), at most 40 iterations and relative tolerance 1e-7, as in §3.6.
  - The objective is offset by its value at the start. Without the offset, the large constant part of the log-likelihood made the relative-reduction test stop the fit after 5 iterations, far from the maximum. This is an implementation detail (Original).
- `bil.models.pulse.synthetic` implements the §3.7 world:
  - 300 players and 30 teams over 6 seasons of 180 game days, with a 150-day offseason;
  - 120,000 directed observations with n ~ Poisson(4) + 1;
  - 5% retirements per season, a third of whom return after one missed season.

## Gate results (seed 2023, 355 players)

| Criterion | Result | Pass |
| --- | --- | --- |
| 1. Block with no evictions equals dense | max \|Δδ\| 1.8e-13, max \|ΔP\| 5.4e-13 | Yes |
| 2. 250-day cohort correlation ≥ 0.98 × dense | 0.78631 / 0.78631 (40 evictions, maximum cohort 325) | Yes |
| 3. Diagonal MLE recovery | σ_ε² and σ_0² within tolerance; **q_O and Q_off,O not covered** | **No** |
| 4. Append invariance | 540 earlier dates identical | Yes |
| 5. Block filter with θ̂ ≥ 0.98 × block with true θ | 0.7857 / 0.7863 = 0.999 | Yes |

**Criterion 3 in detail.** The unrestricted maximum is the best of three fits: from the spec start, from the truth, and a refit from the best. Each profile is the best of three starts.

| Parameter | Truth | Diagonal θ̂ | Profile LR at the truth (95% cutoff 3.84) |
| --- | --- | --- | --- |
| σ_ε² | 1.0 | 0.992 (\|log error\| 0.008 ≤ log 1.1) | — |
| σ_0,O² / σ_0,D² | 4.0 | 4.45 / 4.73 (≤ log 1.5) | — |
| q_O | 0.01 | 0.0004 | **7.61, not covered** |
| q_D | 0.01 | 0.0061 | 1.45 |
| Q_off,O | 1.0 | 3.22 | **4.45, not covered** |
| Q_off,D | 1.0 | 0.92 | 0.07 |

**The cause is diagonal-approximation bias (Experimental).**

| θ | Diagonal-filter log-likelihood | Exact (dense) log-likelihood |
| --- | --- | --- |
| Truth | −632,527.1 | **−632,406.2** |
| Diagonal θ̂ | **−632,512.0** | −632,410.5 |

- The exact likelihood prefers the truth by 4.3 units, while the diagonal likelihood prefers θ̂ by 15.1. So the failure is not optimizer imprecision or plain weak identification.
- Dropping cross-covariances mis-states how much a player's deviation has already been learned. The diagonal likelihood then shifts offensive drift from the daily random walk (q_O → 0) into the offseason jump (Q_off,O × 3.2).
- On this panel the ratings are nearly unaffected: criterion 5's ratio is 0.999. The failure concerns θ itself, which the spec treats as a reported parameter and which `drift-season` and the runtime guard depend on.

## Options (for maintainer decision, not taken)

1. **Exact-filter MLE on a reduced window.** Fit θ with the block filter on a subset of the pre-2023 period, for example 2–3 seasons. That makes each pass about 10× cheaper than a full-history block pass, which this panel's timing puts at roughly 30–60 min (not measured on real data). The gate's criterion 3 would be rerun with the block-filter MLE.
2. **Keep the diagonal MLE and amend criterion 3.** Report θ as diagonal-filter pseudo-parameters, with criterion 5 (rating quality under θ̂) as the binding check. This weakens a preregistered criterion and needs an explicit amendment.
3. **Fit θ on another basis**, for example a different likelihood approximation that keeps within-game cross-covariance. That is new method work and would need its own gate.

Until one is chosen, #360 is blocked and #361 (which freezes Current PULSE) waits. The Season PULSE arms of #361 do not depend on this.
