# Expanded-history SPM and Expected Impact

Proposed protocol draft for [#169](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/169). **Status: draft, not frozen.** No SPM has been fit on expanded labels, and no outcome has been scored under this protocol. **Evidence class:** Original / Experimental, retrospective and capture-bound development evidence. All outcome seasons listed here have already been examined. The question is whether more labeled history makes the box prior and the prior-informed EI better, rather than just bigger.

## Starting points and reproduction gate

- **Frozen references.** The baselines are #30 raw-box SPM (`issue-30-v2`) and #148 Skills-trained SPM (`issue-148-v1`). The #148 result left raw-box EI as the baseline. Both are retained unchanged, along with every negative result.
- **Reproduced for #169.** Rerunning #30 at its clean commit `b2fd49d` reproduced `results.json` (`30881ae3…`) and `final_contiguous_fit.json` (`1025774a…`) byte for byte. #148 was rerun at `a8c6f16`, the preregistered tree of the archived run's local commit `8fe3528`. Its bundles, fits, K0, comparison and both prediction arrays reproduced byte for byte. Only the wall-clock `fit_seconds` fields differ. See the [#169 handoff](../agent-runs/2026-11-28-issue-169-protocol.md).
- **What expansion changes.** Under K365's 730-day cap, the 2018–19 through 2022–23 target labels have no kernel support from 2014–15 or earlier. They are therefore identical in `matched_10` and `expanded_15`, which #168 checks as its negative control. Expansion changes SPM training in two ways.
  - **Additional labeled target seasons.** About 2,276 player-seasons (#148 final fit) become roughly 6,800 across 15 seasons.
  - **Relabeled shared historical seasons.** Added seasons give kernel support to neighbouring seasons already in `matched_10`. For example, 2004–05 supports 2005–06 and 2006–07, 2008–09 supports 2007–08, and 2014–15 supports 2015–16 and 2016–17. Report per-season label deltas and the added kernel mass for every shared season.

## Training arms

- **Labels.** Use only #168 K365 checkpoints at the five shared origins, closing 2018–19 through 2022–23. Each arm consumes its own checkpoint at that origin, with all of its target seasons. Verify the checkpoint manifest SHA-256, the frozen #168 protocol digest, the #161 registration digest, the label-file and label-table digests, convergence and finite values before reading any label. Consume only receipts audited under #171. Use the per-season `forward_support` flag for the existing one-sided weighting.
- **Arms.** `matched_5` is the ownership-filtered #30 contiguous control. `matched_10` is the ownership-filtered #30 extended reference. `expanded_15` is primary and adds 2004–05, 2008–09 through 2010–11 and 2014–15 to the trained SPM seasons. `conditional_16` adds 2012–13 as a sensitivity only.
- **Primary attribution.** `expanded_15 − matched_10`. Secondary: `matched_10 − matched_5`, which replicates the #30 extended contrast, and `conditional_16 − expanded_15`.
- **Decomposition.** This is descriptive. A `relabel_10` arm trains on `matched_10`'s ten target seasons but uses `expanded_15`'s labels for them. `relabel_10 − matched_10` isolates the relabeling of shared seasons. `expanded_15 − relabel_10` isolates the added training seasons.
- **Estimator.** Keep #120's estimator unchanged: Full, Zero, Mean and One-stat candidates (**Full** is the only candidate fed to EI; the others are K0 controls), side weights `n / (n + 1000)`, transforms, ridge 0.05, and the joint ≥250-possessions-per-side cohort with positive-minute target-season box history. Do not retune for breadth. Compare the `matched_5` refit with frozen #30 descriptively. The differences must be explained by the 29 #138 ownership-excluded possession rows. `matched_10` has 31 such rows relative to frozen `extended`.
- **Features and clocks.** For a label in target season `S`, compute features from box appearances strictly before the day after `S`'s pinned final game. That cutoff must be at or before the label's origin. Use the #161 box snapshots and digests for every season, under the box-v1 contract. Roster ages are scorer-slice inputs only. Seasons without a pinned age asset report age slices as unavailable, and no new age capture is made.
- **Skills-trained variant (stage 2).** This needs `bil.features.skill_bundle` fits for each new target season, using #148's recipe of the three preceding seasons, its settings and `check_bundle`. If any required lookback season lacks a pinned box snapshot, for example 2011–12 or 2013–14 before verification, that target season is unavailable for the Skills variant. Report the reduced cohort; do not impute it. The raw-box arms do not depend on stage 2.

## Outcomes, all development

1. **K0 agreement.** Use #120 §4's frozen contiguous K0 labels, the four 2019–23 season openings, the player-cluster intervals and the slices, identical across arms. Report RMSE, MAE and bias by side and total, for Full against Zero and One-stat and for each arm contrast. K0 is a surrogate diagnostic. Each opening uses only an SPM fit from an earlier origin, so the scored K0 season's games are never in its training labels.
2. **Matched EI.** Swap only the SPM fit into the #125/#148 pipeline: W2 window, 8,000/8,000 penalties, the same row sets, context, blocks and possession identities. Fit and freeze the predictions for all arms before any scorer opens outcomes, then verify ordered key equality with the archived #148 `ei_raw` arrays. Development folds are 2021–23 and outer folds 2023–25. Score possession MSE with paired game- and week-cluster percentile intervals (2,000 draws, seed 169), plus team-game RMSE.
   - **Origin map.** This is fixed before fitting and copies #148. The SPM fit closing 2020–21 serves EI 2021–22, the 2021–22 close serves 2022–23, and the 2022–23 close serves both 2023–24 and 2024–25.
   - **Origin eligibility.** Every EI season uses only an origin whose cutoff precedes its first game. No later origin is ever substituted.
3. **Primary rule.** The primary test is raw-box Full `expanded_15` against `matched_10` in EI possession MSE, pooled over the 2023–24 and 2024–25 regular seasons.
   - The result is *development-favorable* only if both conditions hold: the paired 95% **game-cluster** percentile interval lies entirely below zero, and the point delta is negative separately in 2023–24 and in 2024–25.
   - There is no minimum effect size. The week-cluster interval is reported but does not govern.
   - Everything else is descriptive: playoffs, development folds, K0, the decomposition and the secondary contrasts.
   - The Skills variant applies the same rule to Skills-trained `expanded_15` against Skills-trained `matched_10`, as a separately reported secondary result.
4. **Target diagnostics.** For every training season and arm, carry #168's split-half reliability, exposure and convergence records. A season is dropped from every arm that contains it if #168 marks it unavailable or nonfinite, or if its final-origin Spearman–Brown split-half reliability is below **0.40** on either side. The 0.40 threshold is fixed from the frozen #28 range of 0.55–0.69 and is not chosen from the new seasons. Report the reduced cohorts. Do not substitute seasons.
5. **Slices.** Era (2004–11, 2012–17, 2018–23 training share), #161 verification strata (`no_livedata`, `no_datanba`, retry games), role, minutes, shot volume, exposure, cold-start and intercept-fallback possessions. Also report the per-season training coverage, missing features (notably `fg3_pct`), runtime and peak RSS.

## Confirmation, leakage and stopping

- **No confirmatory claim here.** A candidate can be confirmed only by a separately registered comparison on unexposed games, such as a prospective 2026–27 window frozen before its games are played. #44's box-only shadow protocol stays unchanged.
- **Inputs never used.** EPM outputs, 2025–26 possession data and any label from an origin later than the fit are never used for training, selection or tuning. External EPM comparisons are post-freeze and descriptive, if permitted at all.
- **Leakage tests.** An appended later season leaves every earlier-origin SPM fit and opening artifact byte-identical. A late Skills parent refuses. Changing later lineup IDs leaves opening artifacts byte-identical, as in the #30 v2 test.
- **Stopping.** If `expanded_15` does not meet the primary rule, or #168 labels fail reliability for the added strata, keep the #30 raw-box baseline and archive the candidate with its full results.
- **Deliverables.** Versioned, digest-pinned SPM coefficient bundles per arm and origin, prediction arrays, a run manifest and a results report. An independent review then makes a keep/promote recommendation. Promotion and any canonical change still need separate maintainer approval.

## Dependencies before freezing

- #168 publishes the five modern-origin checkpoints for all four arms, with audited receipts. See [#171 note 3](data-quality-v2-audit.md#non-blocking-notes).
- Independent review of this draft and of a fit-only runner.
- A separate fit-only replay of one origin before scaling, as #168 did.
