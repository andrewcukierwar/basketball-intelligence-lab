# Regular-season-only sensitivity for near-threshold seasons

**Registration:** [#162](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/162) under [ADR-0045](../DECISIONS.md#adr-0045--regular-season-only-training-sensitivity-for-near-threshold-seasons). Experimental and retrospective. This registers inputs and the contrast design only. No target was fitted and no outcome was read.

- **Machine-readable registration:** [`regular-season-sensitivity-v1.json`](regular-season-sensitivity-v1.json), pinned in `bil.models.rapm.regular_inputs`.
- **Unchanged:** canonical eligibility (ADR-0022), the [#161 registration](expanded-rapm-cohort.md) and its loader. The four seasons stay unavailable for canonical use, and their playoffs are excluded here.

## Added seasons

Each season is one playoff game short of the ADR-0022 floor ([playoff audit](historical-playoff-recovery-audit.md)). The regular-season requirements are unchanged and all hold.

| Season | Build / row set | Regular accepted | Unresolved | Box minutes retained | On-court players, ≥250 each side | Regular eligible rows |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 2002–03, history only | `issue-53-two-rules-v1` / `issue-162-rows-v1` | 1,172 / 1,189 | 80 (0.037%) | 98.57% | 428, 364 | 188,234 |
| 2003–04 | `issue-53-two-rules-v1` / `issue-162-rows-v1` | 1,170 / 1,189 | 51 (0.024%) | 98.40% | 442, 377 | 185,418 |
| 2011–12 | `issue-115-v2` / `issue-162-rows-v1` | 979 / 990 | 59 (0.032%) | 98.85% | 478, 412 | 156,703 |
| 2013–14 | `issue-115-v2` / `issue-162-rows-v1` | 1,218 / 1,230 | 64 (0.027%) | 99.02% | 482, 422 | 200,672 |

- **Checks.** Every build passes all 26 hard checks against its snapshot. There are no modeled #138 ownership conflicts and no timing-audit violations.
- **Rows.** Row sets were built in the canonical variant from `origin/main` `6f63d0f` with a clean tree, into new directories. The registration pins every row, build, snapshot and box digest.
- **Missingness.** The JSON lists each regular-season quarantine with month, teams and reason.
  - Quarantines are spread over 16–23 teams per season.
  - No calendar month holds more than six of a season's quarantines. The largest share is 2011–12 March: 6 of 11 in the lockout season.
  - Reasons are parser errors, unsupported reorders, plus-minus mismatches and missing period markers, as in [#53](historical-backfill-2001-2017.md).
  - Quarantined games keep their box appearances for box features, as in #161.
- **Strata.** All four seasons lack liveData and data.nba, so their verification shares NBA lineage (ADR-0044 tier T2 at best). Keep the `no_livedata` and `no_datanba` strata in every report.

## Cohorts

| Arm | Seasons | Eligible rows |
| --- | --- | ---: |
| `expanded_15` (reference, #161 matched frozen) | 15 | 3,162,069 |
| `regular_18` (candidate) | `expanded_15` + 2003–04, 2011–12, 2013–14 regular seasons | 3,704,862 |
| `regular_19_history` | `regular_18` + 2002–03 regular season | 3,893,096 |

- **2002–03.** It enters only the longer final-RAPM history (ADR-0045). It is never a target season handed to SPM (#169), never an origin and never an outcome season.
- **2012–13.** The arms build on `expanded_15`, not `conditional_16`, so the 2012–13 sensitivity stays separate.
- **Selection.** Like #161, an earlier origin opens only seasons through its close.
- **Input-only verification.**

  ```sh
  uv run python -m bil.models.rapm.regular_inputs verify data --cohort regular_18
  uv run python -m bil.models.rapm.regular_inputs verify data --cohort regular_19_history
  ```

## Contrast design

The design reuses the #168 estimand, penalties (2,000 / 4,000), K365 primary kernel (730-day cap), scoring rules, paired full-game bootstrap (2,000 replicates) and artifact gates without change ([#168 protocol](expanded-rapm-target-protocol.md)).

- **What is reported.** Candidate and reference differences in RMSE and MAE on identical games and exposure, plus split-half reliability and label digests.
- **When it runs.** That protocol registers only the #161 arms, so these contrasts need a versioned runner. It runs after the #168 runner is frozen and its first results land. The outcome of each contrast is read only after both arms' predictions are frozen.

| ID | Origin closes (cutoff, exclusive) | Evaluation | Reference | Candidate | Addition with kernel support | Reading |
| --- | --- | --- | --- | --- | --- | --- |
| S1 | 2014–15 (2015-06-17) | 2015–16 | `expanded_15` | `regular_18` | 2013–14 | History breadth, primary |
| S2 | 2004–05 (2005-06-24) | 2005–06 | `expanded_15` | `regular_18` | 2003–04 | History breadth |
| S3 | 2013–14 (2014-06-16) | 2014–15 | `expanded_15` | `regular_18` | 2011–12, 2013–14 | Gap fill: the reference's latest label is 2010–11, so this measures recency and breadth together, not breadth alone |
| N1 | 2018–19 through 2022–23 | 2019–20 through 2022–23 | `expanded_15` | `regular_18` | none | Negative control: labels and predictions must agree within `1e-9` |

- **2002–03 diagnostic, no outcome.** At the 2004–05 origin, compare corrected split-half reliability of the 2003–04 target between `regular_18` and `regular_19_history`.
- **New origins.** S2's cutoff (2005-06-24) and S3's (2014-06-16) are new origins, not among the #168 cutoffs. Each is the day after that season's final game. For S3 the reference arm opens `expanded_15` through 2010–11 (`regular_inputs.reference_close`). The future runner must take target seasons from `regular_inputs.target_seasons`, which leaves out 2002–03.
- **Kernel support.** Before using any outcome, verify positive kernel weight for the named additions in each contrast. A contrast whose addition has zero weight is reported as unavailable.
- **Exposure reporting.** For every contrast, report model exposure for the added seasons by month, team and margin band.
- **Representation and decision.** Possessions stay stable-lineup only. A favorable result is a research candidate and changes no canonical policy.

## Exposure and leakage

- **Labels.** The registration reads no 2023–24 or later outcome, EPM or Skills fit data. All added rows are dated before 2014-06-16.
- **Prior exposure.** The four seasons' row sets are new. Their builds and quarantine lists were exposed by #53, #111, #115 and the #175 audit.
- **Reference results.** The evaluation seasons' outcomes were exposed to the #28 and #30 references, so every contrast is retrospective development evidence.

## Execution and forecast pins

Fit and score S2, S3 and S1 in evaluation-date order. Independently review the executable fit and score code before running either phase. Use the normal #168 offset from the reference’s latest label. For S3 the offset’s level is 2010–11 for both arms. Require positive candidate weights on each registered addition, the exact #162 and #161 registrations, and a converged finite fit. Preserve signed labels, per-season label hashes, fit receipts, and the distinct scope for 2002–03.

An outcome-free projection writes ordered game, stream and possession keys together with the paired predictions. The scorer checks the separately SHA-pinned fit and forecast receipts and reconstructs those exact keys before opening outcomes. Use a common roster exposure filter for each contrasted pair. For N1 replay the five latest-label controls and score only the first four next-season development folds. Save all regular-18 target tables at the five modern origins for a separately registered SPM comparison. Each #162 phase remains separate from the #169 primary cohort.
