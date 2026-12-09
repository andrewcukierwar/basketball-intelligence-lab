# EPM v2: decayed daily RAPM, split penalties, Skills prior and peer cold fallback (registration)

[Issue #438](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/438) · Parent #212 · Feeds #348 · [EPM methodology](epm-methodology.md) · [Uncertainty register](epm-uncertainties.md) · [Frozen v1 candidate](epm-candidate-manifest-v1.json) · [#215 protocol](final-rapm-history-protocol.md) · [#148 protocol](skills-spm-retraining-protocol.md) · [#218 protocol](impact-identifiability-protocol.md) · [#129 protocol](refresh-cadence-protocol.md)

**Status.** Registration only. No candidate in this document has been fitted on daily cadence, and no outcome has been scored under it. The input audit, parity gates and capacity preflight in §7 come before any scored stage. The protocol takes effect when the independently reviewed document lands on `main`. Its SHA-256 at that commit binds every runner.

**Evidence class.** Every result is **Experimental** retrospective development evidence.

- 2021–22 and 2022–23 were already used for inner development by #35, #148 and #215.
- 2023–25 Gold was examined by #36, #39, #129, #148, #215 and #218.
- 2025–26 Silver is development-exposed through #166.
- Rows are capture-bound rather than contemporaneous, as #215 records under "Eligible history and origins".
- Nothing here is a prospective or unexposed test.

**ADR-0001.** No step trains, selects, tunes, calibrates, thresholds or filters on published EPM values. The only EPM read is the post-freeze descriptive diagnostic in §9. It runs strictly after `epm-freeze-v2.json` is committed.

**Sign convention.** Every difference in this document is **candidate minus reference**. A negative value favors the candidate.

## 1. Question

Does a candidate built only from mechanisms **Documented** in `/about/epm` beat the method of `ei-v1-daily-r1pp-frozen` (`ei_daily`) on 2021–23 daily development folds? The mechanisms are:

- exponential time decay in the final RAPM (`EPM-U14`);
- separate offense and defense penalties;
- an Estimated Skills → linear SPM prior (`EPM-U05`/`EPM-U06`).

Conditional on the winner, does the #218 peer cold-start fallback (`EPM-U09`, an open convention) add a net improvement?

## 2. Common row universe, context and scored keys

Every arm in every stage, including the v1 replay, uses one row universe and one key pool. That way no contrast mixes a row filter in with the treatment.

- **Rows.** Use accepted, adjudicated stable-lineup regular and playoff possessions from #161 `expanded_15`, with the registered #138 ownership anti-join. This is #215's "Primary final history through 2022–23" rule; it is pinned by #215's [input audit](final-rapm-history-inputs-v1.json) and re-pinned in §7. The arms differ only in which of these rows fall inside their support and how those rows are weighted.
- **Context.** At each origin, fit the context-only model (home, score and time) on the matched `W2` rows, exactly as #215 does under "Incumbent and fit contract". Every arm holds those context coefficients fixed and refits only the residual intercept and the player deviations. No arm refits context on decayed rows.
- **Scored keys.** An origin `C` scores every possession in the common universe whose Eastern played date is `C`. Regular-season and playoff possessions are scored separately. Every arm scores the identical key set, and a key with a missing forecast in any arm stops the run.
- **Fixed components.** These are held at the v1 definitions in the [frozen manifest](epm-candidate-manifest-v1.json):
  - the #135 as-of roster;
  - #129 daily on-court and box refresh;
  - the unpenalized residual intercept;
  - the response in points per 100, with offense +1 and defense −1;
  - absolute, unnormalized row weights.
- **Bootstrap.** 2,000 resamples, seed `438`, with whole-game and Monday-start-week clusters. K0 uses player clusters.

## 3. Folds and leakage boundary

- **Daily development origins.** In 2021–22 and 2022–23, the origins are 1 October and every game day through the last playoff game, following the #129 `daily` row of its cadence table. Each origin fits on rows with Eastern played dates strictly before `C`.
- **Block development folds (stage 1 only).** These are #35's `season_blocks`: R1–R4 at 1 October, 1 December, 1 February and 1 April, then P at the first playoff date. Each block fits at its cutoff and scores its whole games up to the next cutoff.
  - The **eight regular-season blocks** (R1–R4 × 2 seasons) select.
  - The two P blocks are scored after selection and never choose anything.
- **Audited dates.** For possession and box rows, the audited date is the played date. For SPM fits, Skills bundles and surrogates, it is the fit cutoff or origin. The capture date is recorded but not audited, because captures postdate play.
- **Global boundary.** Every audited date used by development selection is before 2023-07-01.
- **Per-origin boundary.** At every origin `C`, the runner asserts and records the following:
  - every fit row and box row used is dated strictly before `C`;
  - the serving SPM fit's origin is before `C`;
  - every Skills bundle passes `check_bundle(bundle, C, S)` for its season `S`;
  - every #148 fit's label closure (the day after the closing season's pinned final game) is on or before the first origin it serves.

  In particular, the #148 fit closing 2020–21 must have its origin before 2021-10-01, and the fit closing 2021–22 must have its origin before 2022-10-01.
- **Outer folds.** These are scored only after the freeze (§8) and never feed back into specification, thresholds or calibration.

## 4. Search space

### 4.1 Prior source and cold priors

- **`raw`.** The frozen #30 raw Full SPM, using #35's season-specific dated fits: origin 2021-07-21 for 2021–22 and 2022-06-17 for 2022–23.
  - The prior features are positive-minute box appearances in the previous calendar season and in the current season strictly before `C`, from the original #35 box snapshots.
  - A player without such history gets both raw-SPM intercepts. These are the v1 explicit cold priors.
- **`skills`.** The #148 Skills-trained linear SPM on frozen #125 DE-tuned Estimated Skills, with the fit closing 2020–21 serving 2021–22 and the 2021–22 close serving 2022–23.
  - Features at `C` are `bil.features.skill_bundle` values computed from box rows played strictly before `C`, using the #125 archived bundle for season `S` under its recorded settings. `check_bundle` and the pinned source-view check in `bundle_values` must pass.
  - "Has box history" follows #125/#148: at least one positive-minute appearance in seasons `S-3` through `S` before `C`, as built by `bundle_values`. This keeps the returning-veteran carryover that motivates the arm.
  - A player without that history gets both intercepts of the serving Skills fit.
  - The cold sets of the two arms therefore differ. Their sizes and overlap are reported at every origin.
  - If the audit cannot reproduce the as-of Skills values at every 2021–23 origin, or the Skills parity gate in §7 fails, the `skills` arm is **unavailable**. It is reported as such and is not substituted.

### 4.2 Decay family

These definitions follow #215's "Registered comparison" section. Age is elapsed Eastern days before the cutoff. Raw weight is `0.5 ** (age / half_life)`, and weights are absolute.

| Code | Support | Weights |
| --- | --- | --- |
| `W2` | Rows played 1–730 days before `C` | Unit (v1) |
| `W5-H365` | 1–1,825 days | 365-day half-life |
| `W5-H730` | 1–1,825 days | 730-day half-life |
| `CAREER-H365` | All rows in the common universe before `C` | 365-day half-life |
| `CAREER-H730` | All rows in the common universe before `C` | 730-day half-life |

### 4.3 Penalties `(λ_O, λ_D)`

Use #215's seven pairs, in this order: `(4000,4000)`, `(8000,8000)`, `(16000,16000)`, `(4000,8000)`, `(8000,4000)`, `(8000,16000)`, `(16000,8000)`.

That gives 2 × 5 × 7 = **70 configurations**.

## 5. Staged selection (all stages strictly pre-2023)

A full daily grid needs about 70 × ~410 origins, roughly 28,700 fits, many of them career-size. That exceeds the single-worker budget in §7. The staging below is fixed now.

1. **Stage 1: block penalty screen.**
   - Fit all 70 configurations on the eight regular-season blocks. That is 560 fits, plus 140 descriptive P-block fits.
   - For each `(prior, decay)` cell, select the pair with the lowest pooled regular-season possession MSE over the eight blocks. Ties follow #215's rules: within 1e-6, prefer `(8000,8000)`, then the earliest listed pair.
   - Output: up to 10 finalists, and the full 70-cell table with per-block values.
2. **Stage 2: daily finalist run.**
   - Run every finalist and the **v1 replay**, `raw × W2 × (8000,8000)`, on every daily origin in §3. The v1 replay is the frozen candidate's method on the common universe with #35's dated priors, not the frozen outer arrays. At every origin, record how many W2 rows the #138 anti-join removes, to show how far the replay is from the unfiltered method.
   - Freeze each origin's keys and predictions before outcome access, following #215's "Fit, score and decision gates" item 1.
   - **Selection.** The candidate is the finalist with the lowest pooled 2021–23 regular-season possession MSE. Ties within 1e-6 are broken lexicographically: prior `raw` before `skills`, then decay in the §4.2 table order, then penalty pair in the §4.3 order.
   - **Promotion gate against the v1 replay.** All of the following must hold:
     - (a) the pooled regular-season MSE difference has paired game-cluster and week-cluster 95% upper bounds both below 0;
     - (b) the regular-season difference is negative in each season;
     - (c) **playoff guardrail:** the pooled playoff MSE difference's week-cluster 95% lower bound is at most +0.25;
     - (d) **K0 guardrail:** the pooled centered total K0 RMSE difference over the 2021-10-01 and 2022-10-01 openings has a player-cluster 95% lower bound of at most +0.01. The K0 surrogate is defined in §6.

     Rules (c) and (d) use #218's lenient "material harm" form: they fail only when the whole interval lies above the threshold. Their point estimates are reported regardless.
   - If the selected finalist fails, **retain the v1 method**, which means `ei_daily` stays the reference. The runner-up is not tried. Selecting among up to 10 finalists on the same folds makes a passing gate optimistic by construction, and the result is reported that way.
3. **Stage 3: isolated cold-fallback toggle.** This runs only if stage 2 promotes. The stage-2 candidate is rerun daily with the #218 cold replacement proxy, made precise for the new arms:
   - **Treated player.** A player with no box history under the §4.1 rule and no positive unweighted possession count in either role within the arm's own fit support at `C`. Only that player's prior changes. Context, deviations and intercept are reused.
   - **Peers.** Box-history players with 1–249 **unweighted** possessions in that role within the arm's own fit support at `C`. Their equal-player mean of that date's arm role priors is the replacement. At least 20 peers are needed in both roles; otherwise the arm's cold pair is used and the support failure is recorded.
   - **Negative control.** Forecasts must match the stage-2 candidate exactly on every possession with zero treated slots.
   - **M11 export.** The same role-specific pair is used in the absent-player team fallback.
   - **Promote the toggle only if** all of the following hold against the stage-2 candidate:
     - the pooled regular-season MSE difference has game and week upper bounds below 0;
     - the difference is negative in each season;
     - guardrails (c) and (d) pass.
   - **Departures from #218.** #218's 0.25 minimum improvement and its 100-treated-games-per-season floor both applied to a treated-subset endpoint. This endpoint covers all possessions, where #218 measured −0.0846 on 2023–25, so both are dropped. This is a **data-informed** design change. It is labeled as such in the results and in the decision record of `epm-freeze-v2.json`. Treated-slot counts, peer support and the ADR-0058 centering interaction are reported descriptively.

If stage 2 retains v1, stage 3 is not run, and #348 uses `ei-v1-daily-r1pp-frozen`.

## 6. K0 guardrail surrogate

The 2021–22 and 2022–23 surrogates are new; #215 built them only for 2023–24 and 2024–25. Each is built from that season's regular-season rows in the common universe with #215's recipe:

- a joint zero-prior fit with unit weights and unpenalized home, score and time context;
- #28 evaluation-K0 penalties of 2,000/4,000;
- one common cohort of players with at least 250 K0 possessions in each role;
- within each season, each role's equal-player cohort mean subtracted from every arm and from K0, with offense and defense summed into total.

Each arm predicts the cohort using its opening ratings at 1 October, or the cold prior for missing players. The surrogate targets are disjoint from the opening fits, which use rows before 1 October, and all predate 2023-07-01. Each surrogate's digest is recorded before any opening prediction is joined.

## 7. Input audit, parity gates, capacity and tests (before any scored stage)

- **Input audit** (`docs/research/epm-v2-inputs-v1.json`).
  - Pin every parent digest: the #161/#138 rows and ownership keys, the #35 dated raw fits, the #148 fits, the #125 bundles, the box snapshots and the #215 private inner receipt (`569f2e833946c2c49607b55f8752c83d8f027ef85288f790fd8133df8907d7a0`).
  - Record per-origin row and weight support, and the maximum audited date per fold.
  - Run the per-origin assertions in §3 and the daily Skills reproducibility check in §4.1.
  - Confirm that the #215 inner output holds the fitted player-role rating and intercept arrays for the eight W2 (8000/8000) block fits, and pin their digests. If they are missing, the daily v1 anchor instead compares predictions on each cutoff's first game day, after asserting that no rows or box rows in the universe fall between the cutoff and that day. The audit records which form applies before any scored stage.
- **Parity gates.** A failed gate stops the stage.
  - **Raw stage 1.** All 35 `raw` cells must reproduce the per-cell pooled inner MSE in the #215 inner receipt to 1e-6. #215's inner table covered these seven penalty pairs for the five decay codes used here.
  - **Daily v1 anchor.** At each of the eight block cutoff dates, the stage-2 v1 replay's fitted player-role ratings and residual intercept must equal #215's W2 (8000/8000) inner block fit at that cutoff to 1e-6. Daily and block fits coincide on a cutoff date. The comparison is on fitted arrays, not that date's possessions, because no games are played on the two 1 October cutoffs. No archived 2021–23 daily v1 arrays exist; #129 ran only 2023–25.
  - **Skills.** `skills × W2 × (8000,8000)` at the block cutoffs must reproduce the archived #148 2021–23 development-fold predictions to 1e-6 if the audit finds #148's row set equal to the common universe. Otherwise it must reproduce #148's recorded per-cutoff prior values to 1e-9. If neither archived reference can be matched, `skills` is unavailable. #148 used the unfiltered #125/#35 row sets, so the prior-value branch is the expected one.
  - **Outer.** The outer v1 arm must reproduce the #129/#218 daily possession arrays at gap 0.0.
- **Capacity.** Run on one worker with a 6 GiB peak RSS limit. First fit the largest 2022–23 CAREER origin at both half-lives with generated responses.
  - **Stage 1:** at most 720 fits and 90 minutes. #215 ran 522 solves in 21.44 minutes.
  - **Stage 2:** at most 11 configurations × the audited origin count, in 12 hours.
  - **Stage 3:** one configuration × the origin count, in 2 hours.

  If the preflight projects any stage beyond its budget, pause and register a reduced design before scoring.
- **Tests.**
  - same-day and future-row poisoning;
  - the prior-fit and Skills-bundle cutoffs;
  - no dependence on future-only player IDs;
  - finite, non-negative weights;
  - convergence and finite values;
  - sparse-against-dense oracle parity at 1e-6 on a sampled subset;
  - the stage-3 negative control.
- **Immutability.**
  - Do not modify `ei-v1-daily-r1pp-frozen`, the frozen replay hashes for #35, #36, #39, #42, #129 and #226, M11's `ei_daily` parity, or any `docs/research/*freeze*.json` code hash.
  - New code goes in new modules under `bil.models.epm`. Before each commit, recompute every freeze's code hashes and confirm that the drifted list does not grow.

## 8. Freeze and outer validation

- **Freeze.** After stage 2, and stage 3 if it runs, commit `docs/research/epm-freeze-v2.json`. It pins the code commit, configuration hash, parent digests, this protocol's SHA-256 and the decision, including "retain v1". Record **ADR-0060**; ADR-0059 is used by #395.
- **Outer validation** (`docs/research/epm-validation-v2.md`), run only for a promoted `epm_v2`:
  - side-by-side `ei_daily` and `epm_v2` on 2023–25 Gold and 2025–26 Silver through the #347/#403 M11 harness, in the `context_matched`, `context_calibrated`, `var_mse`, `context_free` and native possession views;
  - regular season and playoffs, with game- and week-cluster intervals;
  - team-game margin RMSE, win log loss, Brier and calibration slope, under projected and oracle minutes, with the shared walk-forward pre-2023 OLS heads;
  - opening K0 and next-season RAPM stability;
  - cold, low-exposure, rookie and traded slices.
- **Reporting.** Report every slice without post-hoc retuning. A promoted `epm_v2` that degrades outer `var_mse` or team-game outcomes is reported as such and does not reverse the freeze.
- **Export.** For #348, export canonical daily `epm_v2` Parquet ratings compatible with `m11_run --adapter`, keeping `ei_daily` v1 parity intact.

## 9. Post-freeze external diagnostic

Only after `epm-freeze-v2.json` is committed, compare `epm_v2` and v1 descriptively with the pinned #225 2024–25 Expected EPM snapshot. This comparison cannot change any choice above.

## 10. Exclusions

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

## 11. Falsification

- If stage 2 retains v1, record the negative result, and #348 keeps `ei-v1-daily-r1pp-frozen`.
- If `skills` is unavailable, the study runs on `raw` only (up to 5 finalists) and says so. It is not re-registered as a different question.
