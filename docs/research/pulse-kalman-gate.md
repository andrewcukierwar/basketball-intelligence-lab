# Current PULSE Kalman filter: synthetic recovery gate (#360)

**Status (2026-12-10): the gate passes under the preregistered ADR-0067 joint-LR rule** (seeds 2025–2027, pooled LR 14.08 ≤ 32.67; see the first section). Earlier statuses follow.

**v2-amended status (true when written; superseded by ADR-0067): the gate still fails, on σ_0,O² alone.** After the approved post hoc amendment (ADR-0066: σ_0² judged by 95% profile coverage), the σ_0,O² profile LR is 6.62 > 3.84. Every other check passes. #360 again stops before the real-data fit, and a second maintainer decision is needed (see "v2-amended"). The original v2 status follows.

**v2 status (true when written; superseded): the upgraded gate failed on one binding sub-check.** In the main world, σ_0,O² was 6.97 against a true 4.0, outside the ×1.5 tolerance of criterion 3. Every other binding check passed. Spec §3.7 (amended at #475) says #360 stops before the real-data fit and reports. **No real-data θ fit, rolling-prior build or Current PULSE build has been run.** The tolerance has not been changed after the fact. A maintainer decision is needed (see "Options (v2)").
**Specification:** [pulse-methodology.md](pulse-methodology.md) §3.6–§3.7, as amended at #475 (ADR-0064).
**Results:** [pulse-kalman-gate-v2.json](pulse-kalman-gate-v2.json), from `scripts/pulse_kalman_gate.py` at commit `11f2d40`, with seeds 2023 (main) and 2024 (stress). It took 24,695 s with 8 worker processes. Diagnostics are in [pulse-kalman-gate-v2-diagnostics/](pulse-kalman-gate-v2-diagnostics/).


**Renumbering note.** When merged with main, which had taken ADR-0065 for #348, this branch's ADRs were renumbered: the σ_0² profile amendment is **ADR-0066** (drafted as ADR-0065) and the joint-LR three-seed gate is **ADR-0067** (preregistered as ADR-0066 in `cfcbd5d`). Committed run artifacts (`*.json`), commit messages and issue comments keep the original numbers.

## Joint-LR three-seed gate (ADR-0067, preregistered): **passed**

**Results:** [pulse-kalman-gate-joint.json](pulse-kalman-gate-joint.json), from `scripts/pulse_kalman_gate_joint.py` at commit `cfcbd5d`. The rule was committed in `cfcbd5d` before any seed was simulated. It took 6603 s with 8 workers. Main-world design, true θ = (σ_ε² 1, q 0.01, Q_off 1, σ_0² 4), with the ADR-0066 lower bounds.

| Seed | 2(ℓ̂ − ℓ_true), 7 df | \|Δℓ\| between starts | σ̂_ε² | σ̂_0² O / D | q̂ O / D | Q̂_off O / D | Criterion 5 ratio |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2025 | 2.18 | 2.2e-08 | 1.004 | 4.97 / 4.89 | 0.0080 / 0.0084 | 1.44 / 1.35 | 0.99998 |
| 2026 | 11.07 | 6.5e-09 | 1.010 | 4.01 / 5.58 | 0.0133 / 0.0043 | 0.00 / 2.45 | 0.99988 |
| 2027 | 0.83 | 4.2e-08 | 1.001 | 3.92 / 3.87 | 0.0083 / 0.0098 | 1.38 / 0.86 | 0.99992 |

- **Pooled LR = 14.08 ≤ χ²₂₁,₀.₉₅ = 32.67** (p = 0.87).
- On every seed the two starts agree within 1.0, the σ_ε² error is within log 1.1, and criterion 5 is ≥ 0.98. **All binding checks pass.**
- With criteria 1, 2 and 4 and the stress-world criteria 2 and 5 already verified in v2, the §3.7 gate as amended by ADR-0067 passes. #360 proceeds to the real-data fit.
- Seed 2023's failures (v2 and v2-amended, below) remain part of the record.
- **Stress world, kept from v2.** Criteria 2 and 5 come from the v2 run, whose stress θ̂ was unbounded: q̂ ≈ 1e-9, below the ADR-0066 bound of 1e-7. Clamping q at 1e-7 changes q·days by under 1e-4 variance units per season, which is negligible next to Q̂_off ≈ 0.4–0.5. Criterion 5's 0.9985 ratio is therefore unaffected in substance.
- **Timing.** The real-data fit was launched after this gate's runner exited. Its result JSON was written at 14:26:36, and the fit started at about 14:26:50.
- **Recurring ridge (Inferred).** Seed 2026, like seed 2023, puts one side's Q̂_off at the lower bound, with σ̂_0² or q̂ absorbing the variance. On 2 of the 4 main-world seeds fitted, the σ_0² / Q_off / q split is weakly identified, even though the joint likelihood is well calibrated. Real-data θ̂ components should be read as a split of total variance, not as separately identified quantities. #361 reports them that way.

## v2-amended gate (ADR-0066: σ_0² by profile coverage)

**Results:** [pulse-kalman-gate-v2-amended.json](pulse-kalman-gate-v2-amended.json). It ran at commit `1fe77eb` and resumed from the v2 checkpoint, taking 6,881 s. Every v2 fit was reused: the two main starts, the eight q / Q_off profiles and the two stress starts. Only the four σ_0² profile fits are new, and they ran with the ADR-0066 lower bounds. The checkpointed θ̂ has Q̂_off,O = 1.04e-6, below the new 1e-5 bound. Clamping it changes ℓ by 1.9e-6.

| Profile (truth fixed) | Start from θ̂ | Start from truth | LR | Covers (≤ 3.84) |
| --- | --- | --- | --- | --- |
| σ_0,O² = 4 | −527039.2229 | −527039.2229 | **6.62** | **No** |
| σ_0,D² = 4 | −527037.2618 | −527037.2618 | 2.69 | Yes |
| q_O, q_D, Q_off,O, Q_off,D (v2) | | | 0.33, 0.60, 1.09, 0.28 | Yes |

- **The two starts agree to 1e-8.** The profile maximum is not an optimizer artefact.
- **Everything else passes.** In the main world: criteria 1, 2, 4 and 5, σ_ε², and the two-start agreement. In the stress world: criteria 2 and 5. These are identical to v2.
- **Reading (Inferred).**
  - The likelihood excludes σ_0,O² = 4 at the 95% level on this one seed. The 48-seed score diagnostics show no systematic σ_0² bias (pooled mean score +0.18).
  - With six profiled parameters at 95% each, a correctly specified MLE fails at least one profile on roughly a quarter of seeds. That rate assumes independence, and the parameters are correlated.
  - A family-wise threshold over 6 profiles (Bonferroni, χ²₁ at 0.05/6) would be 6.96, which LR 6.62 would pass. That would be a second post hoc change. **It has not been adopted.**

### Options (v2-amended, for maintainer decision; none taken)

1. **Stop:** Current PULSE fails the gate, and #361 validates Season PULSE only.
2. **Family-wise coverage (post hoc again).** Judge the six profiles at a Bonferroni-corrected 95% level (LR ≤ 6.96). The current results pass, and no compute is needed.
3. **Preregistered multi-seed calibration** (the v2 option 3). For example, K new seeds, each requiring the exact MLE and 12 profile fits, which is about 4 h per seed with 8 workers. It passes if per-parameter coverage is consistent with 95%. This is the most defensible option and the most expensive.

## v2 gate results (exact block-filter MLE, uncapped drift)

**Main world (seed 2023, 100,002 likelihood rows after the burn-in season)**

| Criterion | Result | Pass |
| --- | --- | --- |
| 1. Block with no evictions equals dense | max \|Δδ\| 1.4e-13, max \|ΔP\| 5.4e-13, Δloglik 1.9e-9 | Yes |
| 2. 250-day cohort ≥ 0.98 × dense, with at least one re-entry | 0.786182 / 0.786173 = 1.00001. 48 evictions, **6 re-entries**, maximum cohort 327 | Yes (no longer vacuous) |
| 3. Exact block MLE recovery | σ_ε² and σ_0,D² within tolerance, all four drift profiles cover, starts agree. **σ_0,O² outside ×1.5** | **No** |
| 4. Append invariance (block and diagonal) | 540 earlier dates identical | Yes |
| 5. Block with θ̂ ≥ 0.98 × block with true θ | 0.78625 / 0.78618 = 1.00008 | Yes |

| Parameter | Truth | θ̂ (two starts agree, Δℓ < 1e-5) | Check |
| --- | --- | --- | --- |
| σ_ε² | 1.0 | 0.991 | \|log error\| 0.009 ≤ log 1.1 ✓ |
| σ_0,O² | 4.0 | **6.97** | **\|log error\| 0.556 > log 1.5 = 0.405 ✗** |
| σ_0,D² | 4.0 | 5.78 | 0.368 ≤ 0.405 ✓ |
| q_O | 0.01 | 0.0115 | profile LR 0.33 ✓ |
| q_D | 0.01 | 0.0071 | profile LR 0.60 ✓ |
| Q_off,O | 1.0 | 1.0e-6 | profile LR 1.09 ✓ |
| Q_off,D | 1.0 | 1.60 | profile LR 0.28 ✓ |

The exact likelihood prefers θ̂ over the truth by 8.3 log-likelihood units: 2Δℓ = 16.6 with 7 free parameters, against a χ²₇ 99% point of 18.5.

**Stress world (seed 2024, NBA-like collinearity: starter probability 0.7, q = 0.001, Q_off = 0.25, σ_0² = 1.5)**

| Criterion | Result | Pass |
| --- | --- | --- |
| 2. Cohort ≥ 0.98 × dense, with re-entry | 1.00007 (6 re-entries) | Yes |
| 5. Block with θ̂ ≥ 0.98 × true θ | 0.55333 / 0.55416 = 0.9985 | Yes |
| 3 (reported, not binding) | σ_ε² 0.993 and σ_0² 1.83 / 1.82 within tolerance. **q̂ ≈ 1e-9 on both sides** (truth 0.001). Q̂_off 0.43 / 0.55 (truth 0.25) | — |

In the NBA-like world, the exact MLE puts all within-season drift into the offseason jump. Daily drift at the scale of q = 0.001 is not identified from three to four seasons of this panel. This bears directly on the real-data fit and on the `drift-season` arm (Experimental).

## Is the σ_0,O² miss a bug? Score diagnostics (Experimental)

For a correctly specified likelihood, the expected score at the true θ is zero. The three scratch scripts in [pulse-kalman-gate-v2-diagnostics/](pulse-kalman-gate-v2-diagnostics/) ran against `src` at `11f2d40` with `PYTHONPATH=src:scripts`. They are stored verbatim as `*.py.txt`, with their outputs (`*.txt`) beside them. Each script computes central-difference scores (step 0.05 in log θ) of the block-filter log-likelihood at the true θ, on independent main-world seeds:

| Run | Seeds | Finding |
| --- | --- | --- |
| `score.py` | 3001–3012 | s0_O score +2.81 ± 0.94 (t = 3.0). s0_D 0.00 ± 1.08. All four drift scores \|t\| ≤ 0.32 |
| `score2.py`, mirrored | 3001–3012, with offense and defense units swapped and z negated | The s0 scores swap exactly: s0_O 0.00, s0_D +2.81. The filter is exactly mirror-symmetric |
| `score2.py`, original | 3013–3024 | s0_O +1.97 ± 1.17 (t = 1.7). s0_D −0.36 ± 1.19 |
| `score3.py` | 4001–4024 | s0_O +0.97 ± 1.12. **s0_D −2.45 ± 0.72 (t = −3.4)**. Eviction effect (window 250 against no eviction) on any score ≤ 0.041 |

- **Why this is not an offense-specific bug.** The generator is distributionally invariant under the mirror, because offense and defense values are exchangeable. The filter is exactly mirror-symmetric (row 2). So the expected s0_O and s0_D scores are equal by construction. The batch t-statistics of opposite sign (+3.0 on offense, −3.4 on defense) show that the per-batch standard errors understate the score's dispersion. They do not show a directional effect.
- **No shared bias.** Across the 48 original-orientation seeds, the 96 s0 scores (offense and defense) average +0.18, close to zero.
- **No eviction bias.** Re-entry with dropped cross-covariance changes no score by more than 0.04.
- **Interpretation (Inferred).** The miss is sampling variance of θ̂ on seed 2023. With only 57 players entering after the burn-in season, and the s0 / Q_off ridge (Q̂_off,O → 0 while σ̂_0,O² rises), a ±50% point tolerance on σ_0² is tight for this world. The diagnostics were run after the failure was seen and are evidence for a decision, not grounds to pass the gate.

## Options (v2, for maintainer decision; none taken)

1. **Keep criterion 3 as written.** #360 has failed. Current PULSE, as specified, does not ship, and #361 freezes Season PULSE only.
2. **Amend criterion 3 (post hoc, labelled as such).** Judge σ_0² by 95% profile-likelihood coverage, as already done for q and Q_off, then rerun the gate. The checkpoint already holds every completed fit, so only the two σ_0² profiles are new, about 1 h. This needs an ADR entry recording that the change followed an observed failure.
3. **Amend criterion 3 to a multi-seed recovery check**, for example median |log error| over K preregistered seeds. This costs about K × 1 h of MLE compute.

Separately from the gate, the stress-world result (q̂ → 0) suggests that the real-data θ̂ may put drift almost entirely into Q_off. Any option that proceeds should state that in advance.

## v1 gate (diagonal-filter MLE, capped re-entry; superseded at #475)

Results: [pulse-kalman-gate-v1.json](pulse-kalman-gate-v1.json), at commit `92d59fb`, seed 2023, 933 s. v1 failed criterion 3 because of diagonal-approximation bias. #475 replaced the θ MLE with the exact block filter.

### What was built (v1)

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

### v1 gate results (seed 2023, 355 players)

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

### Other points for the remedy decision (v1)

- **Optimizer tolerance.** The objective offset in `fit_theta` makes SciPy's ftol test act on f of order 10. The "1e-7 relative" tolerance then becomes about 1e-6 absolute, far stricter than a literal reading of §3.6 (about 0.06 log-likelihood units at 632k). This deviation should be recorded with the chosen remedy.
- **No cap in the diagonal filter.** The diagonal filter has no eviction or cap, so returners' variance grows without limit, while the block filter caps re-entry at σ0². θ is therefore fitted under a no-cap model, and `kalman-diag` differs from `current_pulse` in the cap as well as the covariance. This is a spec ambiguity (§3.6 says it "isolates covariance alone").

### v1 options (resolved at #475 by option 1, exact block-filter MLE)

1. **Exact-filter MLE on a reduced window.** Fit θ with the block filter on a subset of the pre-2023 period, for example 2–3 seasons. That makes each pass about 10× cheaper than a full-history block pass, which this panel's timing puts at roughly 30–60 min (not measured on real data). The gate's criterion 3 would be rerun with the block-filter MLE.
2. **Keep the diagonal MLE and amend criterion 3.** Report θ as diagonal-filter pseudo-parameters, with criterion 5 (rating quality under θ̂) as the binding check. This weakens a preregistered criterion and needs an explicit amendment.
3. **Fit θ on another basis**, for example a different likelihood approximation that keeps within-game cross-covariance. That is new method work and would need its own gate.

Until one is chosen, #360 is blocked and #361 (which freezes Current PULSE) waits. The Season PULSE arms of #361 do not depend on this.
