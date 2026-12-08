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
| 2. 250-day cohort correlation ≥ 0.98 × dense | 0.78631 / 0.78631 (40 evictions, maximum cohort 325) | Yes, but **not informative** (see below) |
| 3. Diagonal MLE recovery | σ_ε² and σ_0² within tolerance; **q_O and Q_off,O not covered** | **No** |
| 4. Append invariance | 540 earlier dates identical | Yes |
| 5. Block filter with θ̂ ≥ 0.98 × block with true θ | 0.7857 / 0.7863 = 0.999 | Yes |

**Criterion 2 is vacuous in the specified world.** The independent review found this.
- Returners miss exactly one season: at most 183 canonical game days, below the 250-day window. So no evicted player ever re-entered on seed 2023, and all 40 evictions were permanent retirees.
- Evicting a player who never returns is exact marginalization, which is why the ratio is 1.0000000000000007.
- Capped re-entry with zero cross-covariance, the one approximation in the block design, was therefore never exercised.
- **Proposal (not adopted):** when the gate is rerun, use a world in which some returners are absent for more than 250 game days.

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
- On seed 2023, the diagonal likelihood moved offensive drift from the daily random walk (q_O → 0) into the offseason jump (Q_off,O × 3.2). That is one seed's outcome, not a general mechanism.
- **Multi-seed check (independent reviewer's scratch runs, seeds 7, 11, 13, 17 and 2023; not committed).**
  - On all five seeds, the diagonal likelihood prefers θ̂ over the truth by 6.6 to 15.1, while the exact likelihood prefers the truth by 2.6 to 9.1. The disagreement is systematic.
  - Criterion 3 fails on 3 of 5 seeds (2023; 11 on q_D, LR 4.37; 17 on q_O, LR 5.34) and passes on 7 and 13. A single-seed pass would have been luck.
  - The direction of the bias is not systematic. Seed 7 drives Q_off toward 0, the other seeds inflate it, and the offense/defense asymmetry flips.
- On this panel the ratings are nearly unaffected: criterion 5's ratio is 0.999. The failure concerns θ itself, which the spec treats as a reported parameter and which `drift-season` and the runtime guard depend on.

## Other points for the remedy decision

- **Optimizer tolerance.** The objective offset in `fit_theta` makes SciPy's ftol test act on f of order 10. The "1e-7 relative" tolerance then becomes about 1e-6 absolute, far stricter than a literal reading of §3.6 (about 0.06 log-likelihood units at 632k). This deviation should be recorded with the chosen remedy.
- **No cap in the diagonal filter.** The diagonal filter has no eviction or cap, so returners' variance grows without limit, while the block filter caps re-entry at σ0². θ is therefore fitted under a no-cap model, and `kalman-diag` differs from `current_pulse` in the cap as well as the covariance. This is a spec ambiguity (§3.6 says it "isolates covariance alone").

## Options (for maintainer decision, not taken)

1. **Exact-filter MLE on a reduced window.** Fit θ with the block filter on a subset of the pre-2023 period, for example 2–3 seasons. That makes each pass about 10× cheaper than a full-history block pass, which this panel's timing puts at roughly 30–60 min (not measured on real data). The gate's criterion 3 would be rerun with the block-filter MLE.
2. **Keep the diagonal MLE and amend criterion 3.** Report θ as diagonal-filter pseudo-parameters, with criterion 5 (rating quality under θ̂) as the binding check. This weakens a preregistered criterion and needs an explicit amendment.
3. **Fit θ on another basis**, for example a different likelihood approximation that keeps within-game cross-covariance. That is new method work and would need its own gate.

Until one is chosen, #360 is blocked and #361 (which freezes Current PULSE) waits. The Season PULSE arms of #361 do not depend on this.
