# EPM v2: decayed daily RAPM, split penalties, Skills prior and peer cold fallback (registration)

[Issue #438](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/438) · Parent #212 · Feeds #348 · [EPM methodology](epm-methodology.md) · [Uncertainty register](epm-uncertainties.md) · [Frozen v1 candidate](epm-candidate-manifest-v1.json)

**Status.** Registration only. No candidate in this document has been fitted on daily cadence, and no outcome has been scored under it. The input audit and capacity preflight in §6 come before any scored stage. This protocol takes effect when the independently reviewed document lands on `main`. Its SHA-256 at that commit binds every runner.

**Evidence class.** Every result under this protocol is **Experimental** retrospective development evidence. The 2021–22 and 2022–23 seasons were already used for #215, #148 and #35 inner development. 2023–25 Gold was examined by #36, #39, #129, #148, #215 and #218. 2025–26 Silver is development-exposed through #166. Nothing here is a prospective or unexposed test.

**ADR-0001.** No step trains, selects, tunes, calibrates, thresholds or filters on published EPM values. The only EPM read is the post-freeze descriptive agreement diagnostic in §8, and it runs strictly after `epm-freeze-v2.json` is committed.

## 1. Question

Does a candidate built only from mechanisms **Documented** in `/about/epm` beat the frozen `ei-v1-daily-r1pp-frozen` (`ei_daily`) on pre-2023 daily development folds? The mechanisms are:

- exponential time decay in the final RAPM (`EPM-U14`);
- separate offense and defense penalties;
- an Estimated Skills → linear SPM prior (`EPM-U05`/`EPM-U06`).

Conditional on the winner, does the #218 peer cold-start fallback (`EPM-U09`, an open convention) add a net improvement?

## 2. Fixed components (not searched)

The following are held at the v1 definitions in the [frozen manifest](epm-candidate-manifest-v1.json) for every arm:

- the two-stage rolling `home_score_time` context offset;
- the #135 as-of roster;
- the explicit per-side cold priors, except in §5 stage 3;
- #129 daily on-court and box refresh;
- the #39/#129 trailing box minutes;
- stable-lineup accepted regular and playoff possessions;
- the unpenalized residual intercept;
- response in points per 100, offense +1 and defense −1.

The same applies to:

- each arm's SPM coefficients, at the dated fit defined in §4;
- the K0 surrogate recipe of #215 §5;
- the bootstrap settings of 2,000 resamples, seed `438`, whole-game and Monday-start-week clusters.

## 3. Folds and leakage boundary

- **Development folds.** 2021–22 and 2022–23 regular seasons and playoffs, scored on **daily cadence**. Origins follow #129: 1 October and every game day. Each origin fits on rows with Eastern played dates strictly before the origin date, then scores that date's realized-lineup possessions.
- **Leakage boundary.** Every input to development selection must be dated before 2023-07-01: rows, box snapshots, SPM fits, Skills bundles, peer pools and the roster. The input audit (§6) records the maximum date of every input and refuses if any is 2023-07-01 or later.
- **Outer folds.** These are scored only after the freeze (§7).
  - 2023–24 and 2024–25 Gold.
  - 2025–26 Silver, through the shared #347/#403 M11 harness.
  - Outer scoring never feeds back into specification, thresholds or calibration.

## 4. Search space

### 4.1 Prior source

- `raw`: the frozen #30 raw Full SPM. Use the #35 season-specific dated fits for 2021–22 (origin 2021-07-21) and 2022–23 (origin 2022-06-17), as in #215 §2.
- `skills`: the #148 Skills-trained linear SPM on frozen #125 DE-tuned Estimated Skills. Use the fit closing 2020–21 for 2021–22 and the 2021–22 close for 2022–23, as in the #148 protocol. Daily Skills feature values must use only box rows before each origin, under the #169 daily Skills clock policy. If the audit cannot reproduce as-of Skills values for every 2021–23 origin, the `skills` arm is **unavailable** and is reported as such, not substituted.

### 4.2 Decay family

Use #215 §4 definitions: age in elapsed Eastern days before the cutoff, raw weight `0.5 ** (age / half_life)` and absolute weights.

| Code | Support | Weights |
| --- | --- | --- |
| `W2` | 730 days | Unit (v1) |
| `W5-H365` | 1,825 days | 365-day half-life |
| `W5-H730` | 1,825 days | 730-day half-life |
| `CAREER-H365` | All admitted history | 365-day half-life |
| `CAREER-H730` | All admitted history | 730-day half-life |

### 4.3 Penalties `(λ_O, λ_D)`

Use the seven #215 pairs in this order: `(4000,4000)`, `(8000,8000)`, `(16000,16000)`, `(4000,8000)`, `(8000,4000)`, `(8000,16000)`, `(16000,8000)`.

That gives 2 × 5 × 7 = **70 configurations**.

## 5. Staged selection (all stages strictly pre-2023)

A full daily grid needs about 70 × ~400 origins, roughly 28,000 career-size fits. That is beyond the single-worker budget in §6, so selection is staged. The staging is fixed now.

1. **Stage 1: block penalty screen.**
   - Fit all 70 configurations on #215's eight inner blocks: the R1–R4 cutoffs and the first playoff date in each of 2021–22 and 2022–23.
   - For each `(prior, decay)` cell, select the penalty pair with the lowest pooled inner regular-season possession MSE. Use #215's tie rules: within 1e-6 prefer `(8000,8000)`, then the earliest listed pair.
   - The `raw × W2` cell must reproduce the archived #215 inner table to 1e-6 MSE. This is a parity gate, not a result.
   - Output: 10 finalists, one per cell.
2. **Stage 2: daily finalist run.**
   - Run every finalist and the v1 replay (`raw × W2 × (8000,8000)`, which must equal `ei_daily` v1) on every 2021–23 daily origin.
   - Freeze each origin's forecast keys and predictions before outcome access, as in #215 §6.1.
   - **Selection.** The candidate is the finalist with the lowest pooled 2021–23 regular-season possession MSE. On a tie within 1e-6, prefer fewer departures from v1: `W2` over decayed, `raw` over `skills`, then H365 over H730, W5 over CAREER.
   - **Promotion gate against v1.** All of the following must hold:
     - (a) the pooled regular-season MSE difference has paired game- and week-cluster 95% upper bounds below 0;
     - (b) the difference is negative in both seasons;
     - (c) **playoff guardrail:** the lower bound of the pooled playoff week-cluster 95% interval does not exceed +0.25 MSE;
     - (d) **K0 guardrail:** the 2022–23 opening centered total K0 RMSE difference has a player-cluster 95% lower bound not above +0.01. This is the 2022-10-01 opening against the #215 K0 surrogate, using the #215 cohort rule.
   - If the selected finalist fails, **retain `ei_daily` v1**. Do not try the runner-up. This step involves selection among 10 finalists on the same folds, so a passing gate is optimistic by construction and is reported as such.
3. **Stage 3: isolated cold-fallback toggle.**
   - Only if stage 2 promotes a candidate, rerun it daily with #218's cold replacement proxy. Use the #218 protocol definition exactly: the equal-player mean of that date's role priors for box-history players with 1–249 role possessions, at least 20 peers in both roles, otherwise the incumbent cold pair.
   - **Promote the toggle only if all of the following hold:**
     - regular-season possession MSE against the stage-2 candidate improves, with game- and week-cluster upper bounds below 0;
     - the improvement is negative in both seasons;
     - the stage-2 playoff and K0 guardrails pass against the stage-2 candidate.
   - No treated-game support floor applies. #218's floor protected a treated-subset endpoint, and this endpoint is all possessions.
   - Report the treated-slot counts, peer support and the M11 snapshot-centering interaction under ADR-0058 descriptively.

If stage 2 retains v1, stage 3 is not run, and #348 uses `ei-v1-daily-r1pp-frozen`.

## 6. Input audit, capacity and tests (before any scored stage)

- **Input audit** (`docs/research/epm-v2-inputs-v1.json`).
  - Pin every parent digest: #30/#35 dated SPM fits, #148 fits, #125 bundles, #215 history rows and ownership keys, the box snapshots, and #218 peer inputs.
  - Record the maximum input date for each fold.
  - Record per-origin row and weight support for the largest CAREER origin.
  - Confirm daily Skills reproducibility as described in §4.1.
- **Capacity preflight.** Fit the largest 2022–23 CAREER origin at both half-lives using generated responses. Budget one worker with 6 GiB peak RSS.
  - **Stage 1:** at most 80 fits and 30 minutes.
  - **Stage 2:** at most 11 configurations × the audited origin count, and 12 hours of wall time.
  - If the preflight projects a stage beyond its budget, pause and register a reduced design before scoring.
- **Tests:**
  - same-day and future-row poisoning;
  - prior cutoff;
  - Skills clock;
  - no dependence on future-only player IDs;
  - finite weights;
  - convergence;
  - sparse-against-dense oracle parity at 1e-6 on a sampled subset;
  - exact v1 parity: the stage-2 v1 replay must equal `ei_daily`'s method at every origin, and the outer v1 arm must reproduce the #129/#218 daily possession arrays at gap 0.0.
- **Immutability.**
  - Do not modify `ei-v1-daily-r1pp-frozen`, the frozen replay hashes for #35, #36, #39, #42, #129 and #226, M11's `ei_daily` parity, or any `docs/research/*freeze*.json` code hash.
  - New code goes in new modules under `bil.models.epm`. Before each commit, recompute every freeze's code hashes and confirm that the drifted list does not grow.

## 7. Freeze and outer validation

- **Freeze.** After stage 2, and stage 3 if it runs, commit `docs/research/epm-freeze-v2.json`. It pins the exact code commit, configuration hash, parent artifact digests, this protocol's SHA-256 and the decision, including "retain v1". Record **ADR-0060**; ADR-0059 is already used by #395.
- **Outer validation** (`docs/research/epm-validation-v2.md`), run only for a promoted `epm_v2`:
  - side-by-side `ei_daily` and `epm_v2` on 2023–25 Gold and 2025–26 Silver through the M11 harness, in the `context_matched`, `context_calibrated`, `var_mse`, `context_free` and native possession views;
  - regular season and playoffs, with game- and week-cluster intervals;
  - team-game margin RMSE, win log loss, Brier and calibration slope, under projected and oracle minutes, with the shared walk-forward pre-2023 OLS heads;
  - opening K0 and next-season RAPM stability;
  - cold, low-exposure, rookie and traded slices.
- **Reporting.** Report every slice without post-hoc retuning. A promoted `epm_v2` that degrades outer `var_mse` or team-game outcomes is reported as such and does not reverse the freeze.
- **Export.** For #348, export canonical daily `epm_v2` Parquet ratings compatible with `m11_run --adapter`, keeping `ei_daily` v1 parity intact.

## 8. Post-freeze external diagnostic

Only after `epm-freeze-v2.json` is committed, compare `epm_v2` and v1 descriptively with the pinned #225 2024–25 Expected EPM snapshot. This comparison cannot change any choice above.

## 9. Exclusions

Out of scope:

- draft-slot, height or age rookie priors;
- nonlinear SPM;
- defensive tracking SPM (#38/#221/#288);
- joint final-RAPM context (#223);
- low-exposure shrinkage (the #218 shrinkage arm);
- linear Skills age and era (#222/#243);
- 15-season SPM targets (#169);
- game-optimized rotations (#224/#240);
- any EPM-label use.

## 10. Falsification

- If stage 2 retains v1, record the negative result, and #348 keeps `ei-v1-daily-r1pp-frozen`.
- If the `skills` arm is unavailable after the audit, the study runs on `raw` only (5 finalists) and says so. It is not re-registered as a different question.
