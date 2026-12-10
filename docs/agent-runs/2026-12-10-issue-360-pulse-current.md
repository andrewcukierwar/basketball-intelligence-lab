# Agent run: Current PULSE upgraded Kalman gate (v2) and implementation; blocked on gate criterion 3

- **Date:** 2026-12-10
- **Status:** Completed (the gate passed under ADR-0067; Current PULSE v1 built). Awaiting independent review
- **Related issues:** #360 (this), #475 (spec amendment, merged), #476 (Season PULSE v4, merged), #361 (waits), #357 (M11b tracker)
- **Branch / commit / PR:** `claude/issue-360-pulse-current`, a draft PR (see #360)

## Objective and authorized scope

#360: implement Current PULSE as specified in pulse-methodology.md §3.5–§3.7, amended at #475. The parts are the rolling as-of prior, an exact block-filter MLE for θ, the active-cohort Kalman filter and seven M11 arms. The synthetic gate (§3.7) must pass before the real-data fit.

## Work completed

- **`kalman.py`.**
  - Date-batched exact block filter with uncapped drift and re-entry, identical in every filter (#475).
  - `include_in_loglik` mask.
  - Concentrated σ_ε².
  - Parallel central-difference L-BFGS-B `fit_theta`, plus two-start `fit_multistart` with a restart of the worse start.
  - Occupied-state compaction: 19.9 s → 13.9 s per pass, with an identical log-likelihood.
- **`synthetic.py`.** Returners after one or two missed seasons. Stress world (`STRESS_THETA`, `starter_prob`).
- **`rolling.py` and `current.py`.**
  - As-of rolling prior, using Season PULSE v4 parents.
  - Directed stints, level μ_d and the `fit` and `build` CLI stages.
  - Seven M11 arms with `uncertainty_std`.
  - Untested end to end on real data, because the gate blocked the fit.
- **`scripts/pulse_kalman_gate.py`.** Upgraded gate with resumable checkpoints. It ran for 24,695 s at `11f2d40`.
- **Gate report.** `docs/research/pulse-kalman-gate.md` (v2 section), `pulse-kalman-gate-v2.json`, and the score diagnostics in `pulse-kalman-gate-v2-diagnostics/`.

## Key decisions and discoveries

- Every binding check passed except one. In the main world, σ̂_0,O² = 6.97 against a true 4.0, a |log error| of 0.556, above log 1.5. Per §3.7, #360 stops. I did not loosen the tolerance after seeing the result.
- **Score diagnostics on 48 extra seeds** (run after the failure). The filter is exactly mirror-symmetric, eviction has no effect on the scores (≤ 0.04), and there is no shared s0 bias (mean score +0.18). The miss is sampling variance on the s0 / Q_off ridge (Inferred).
- **Stress world (NBA-like).** The exact MLE sends q → 1e-9 (truth 0.001). Daily drift is not identified at that scale, which bears on the real-data θ and on `drift-season`.

## Verification performed

- The gate JSON records the results. Main-world criteria c1, c2, c4 and c5 pass; c3 fails on σ_0,O² only. Stress-world c2 and c5 pass.
- Unit tests in `tests/test_pulse_kalman.py` and `tests/test_pulse_current.py`. ruff, ruff format and mypy are clean on the branch. CI runs on the draft PR.
- No real-data θ fit or Current PULSE build was run. `current.py fit` and `build` are unexercised beyond the 2018 smoke run.

## Blockers and remaining risks

- **Decision needed.**
  1. Keep criterion 3: Current PULSE fails, and #361 freezes Season PULSE only.
  2. Amend σ_0² to profile-likelihood coverage, post hoc and recorded in an ADR, then rerun. About 1 h, because the checkpoint resumes.
  3. A preregistered multi-seed recovery check, about K h.
- Real-data runtime and memory of the full-history build are unmeasured.

## Next actions

- Once a decision is made: apply the amendment, if any, through a spec/ADR PR, then rerun the gate from the checkpoint. If it passes, run `python -m bil.models.pulse.current fit`, then `build` into a new `data/processed/pulse-current-v1`, then the M11 checks, Opus review and merge. Then #361.

## Update: option 2 applied; still blocked (2026-12-10)

- **Pre-build fixes.** Every #479 review fix is in at `1fe77eb`:
  - as-of states without off-day leakage, and the rolling prior on every calendar day;
  - MLE lower bounds and the build-guard diagonal fallback;
  - `o_delta_centered`, and the level carryover without playoffs;
  - the marginal `uncertainty_std` documented.
- **New tests:** snapshot-after equivalence, `States.at` append invariance on off-days, the `rate_day` identity, the level carryover and the bounds. The full suite passes (1,535), and ruff and mypy are clean.
- **ADR-0066** records the post hoc σ_0² amendment. Recomputed I(log σ_0²) ≈ 18, not the review's 13.
- **Amended gate:** σ_0,O² profile LR 6.62, not covered. Every other check passes. Still blocked. The options are in the report: stop, Bonferroni family-wise (passes, but post hoc again), or a preregistered multi-seed calibration.
- No real-data θ fit or build has been run.

## Update: ADR-0067 gate passed; real-data fit and build (2026-12-10)

- **Gate.**
  - The maintainer adopted option 3-lite. ADR-0067 was committed in `cfcbd5d` before seeds 2025–2027 were simulated.
  - Joint 7-df LRs: 2.18, 11.07 and 0.83. Pooled 14.08 ≤ 32.67 (p = 0.87).
  - On every seed the starts agree, σ_ε² is within tolerance and criterion 5 is ≥ 0.9999. **Passed.**
- **Fit tooling.** `current.py fit` now checkpoints and resumes every start (`7c223fd`, `e9f9a6f`).
- **θ fit** (`e9f9a6f`, 6,210 s):
  - Window pass 14.2 s.
  - Primary and drift-season starts agree within 1e-7.
  - Drift-season is only 0.55 log-likelihood units worse (LR 1.09 on 2 df).
  - q̂_D and Q̂_off,O sit at their lower bounds. The split is weakly identified, as disclosed in ADR-0066.
- **Build.** `data/processed/pulse-current-v1`: 950 s, peak RSS 3.55 GB, block filter (projected pass 45 s).
- **Checks.** All 7 arms are complete on every calendar day. The M11 adapter checks pass on 4 dates per arm, and the decomposition identity holds to 1.8e-15. Determinism: an identical rebuild gives byte-identical parquets. `parameters.json` differs only in the wall-clock runtime projection.
- **Report:** [docs/research/pulse-current.md](../research/pulse-current.md).
- **Next:** independent Opus review of PR #479, then merge, then #361 (freeze and M11 validation).

