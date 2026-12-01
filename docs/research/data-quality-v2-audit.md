# Data quality v2 independent audit

Incremental independent audit for [#171](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/171), covering artifacts merged under [#159](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/159) through `8318450`. Claude Code ran this audit from a fresh context. Codex implemented the merged work, so the review comes from a different model family. **Evidence class:** Original engineering / Experimental. All replays are retrospective and capture-bound. They opened no new outcome season and no EPM, Skills or downstream data.

This checkpoint is incremental. The final #171 acceptance still requires the workstreams selected for promotion: the remaining #168 contrasts and reliability, #164, #169 and any #133 source.

## Verdict

**No blocking findings.** The merged loader, fit runner and first held-out scorer reproduce exactly from private archives, and the review found no temporal leakage, accounting defect or unregistered selection. The notes below are optional hardening or must be checked when later workstreams merge.

## Artifacts verified

| PR | Merge commit | Main CI | What this audit checked |
| --- | --- | --- | --- |
| #172 (#160 source audit) | `4f4b320` | pass | Read only. Its conclusion keeps #133 blocked, which matches the issue state. |
| #173 (#161 cohort) | `e0c85b3` | pass | Registration digest, nested cohort membership, season cutoffs and coverage records |
| #179 (#178 inputs) | `93329b7` | pass | Code review. The full `conditional_16` dry run was reproduced. |
| #181 (#168 fit runner) | `add5f33` | pass | Code review, plus exact replay of both closing-2005 fits |
| #183 (#182 first score) | `8318450` | pass | Code review, plus exact forecast and score replay |
| #184 (diagnostics) | `36f9db6` | pass | Read only. The #162, #163 and #165 blocks match the issue states. |
| #180 (#164 design, open) | — | pass | Design and exposure converter read. Comments are in the PR. |

## Reproduction

- **Inputs.** `uv run python -m bil.models.rapm.expanded_inputs data docs/research/expanded-rapm-cohort-v1.json --cohort conditional_16` returned 3,368,797 eligible rows. Every season count matched the registration. The run took 6.6 s of wall time.
- **Fits.** A clean detached tree at `8318450` refit `matched_10` and `expanded_15` at the closing-2005 origin into a new private output directory, `issue-171-audit-replay-8318450`. The input digests, every per-season label digest and the label `.npz` file SHA-256 all match Codex's checkpoint from `1f5a674`. The fits used 205,753 and 409,218 rows and took 1.8 s and 3.8 s.
- **Forecast.** Re-running `predict` at `8318450` against the archived checkpoints reproduced the forecast bytes, SHA-256 `15f88702…94cfc`. The receipt digest differs only because the receipt records the head commit that produced it.
- **Score.** Running `score` at `1ce840a` against the archived receipt `15d0548e…7169d` reproduced the archived aggregate JSON byte for byte. That includes pooled ΔRMSE −0.0202 and outcome SHA-256 `0e0061b0…`.

## Leakage and lineage checks

| Check | Result |
| --- | --- |
| An earlier origin never loads later seasons | Pass. The prefix is sliced before any archive opens, and the existing test with an invalid late season covers it. |
| Registered seasons and cohorts are chronological, each origin cutoff equals the registered season close, and each cutoff precedes the next season's first game | Pass. This audit adds a regression test for it. |
| Fit rows are strictly before the origin cutoff and before 2023-07-01 | Pass. Both the per-season and the per-origin guards are enforced. |
| The prediction stage cannot read outcomes | Pass. `include_model_points=False` removes `model_points` from both the context SQL and the row SQL, and `predict` refuses a view that contains it. |
| The forecast is frozen and verified before outcomes are opened | Pass. The receipt, the predictions digest and the exact key identity are verified before `model_points` is loaded. |
| Both arms are scored on identical rows, players and context | Pass. Cold-player masks come from the intersection of the two arms. The common offset comes from the reference arm only. |
| Intercept shift on the centred scale | Pass. The code takes an unweighted mean of `raw − centred`. Centring in `targets.labels` subtracts one exposure-weighted constant per role, so this equals the protocol's exposure-weighted shift. |
| Label player order for `searchsorted` | Pass. `build_matrix` uses sorted `np.unique` player IDs. |
| #138 ownership exclusions | Pass. Keys are recomputed and verified by count and SHA-256 per season. There are 34 across 16 seasons. |
| No EPM, Skills or later-season inputs | Pass. None of the merged #168 modules imports or reads them. |

## Non-blocking notes

1. **Score replay is bound to an unmerged commit.** The scorer requires `receipt.protocol == verify_protocol(...)`, and that value includes `head_commit`. The archived #182 receipt can therefore be re-scored only at `1ce840a`. After the squash merge, that commit exists only on `origin/codex/issue-168-heldout-score`. Deleting the branch would make the documented replay fail. Options: tag every commit cited as a receipt producer, or bind the receipt to the protocol SHA-256 and addendum commit plus the scorer module digest. The same applies to `1f5a674` and to any later #168 receipt. **Resolved 2026-11-28 (ADR-0046):** these commits, and every other off-main commit cited in backticks in `docs/`, now have `replay/<12-hex>` tags on the remote.
2. **Event table digest.** `_excluded_control_keys` verifies `possession.parquet` against the pilot manifest but reads `event.parquet` unverified. Exposure is limited because the derived key set is verified by count and SHA-256, so a substituted event table would have to reproduce the identical exclusions. Verifying `event.parquet` too would close the gap cheaply.
3. **First-contrast scorer is hard-coded.** `expanded_score.py` fixes `ORIGIN=2005`. The 2012–13 and later contrasts reported on #168 rely on code that has not merged. Audit their receipts in the same way before #169 consumes any label artifact.
4. **#164 action shares (PR #180).** In a mixed possession, the action-token rule gives all exposure to the lineups that own a decisive shot or turnover. One example is a long possession by lineup A followed by a dead-ball substitution and a single shot by lineup B. B gets exposure 1, and A's offensive and defensive players get 0 for that clock time. The rule is defensible and preregistered. Report the #110 clock-fractional result for the same cohort alongside it, so a reviewer can see whether the verdict depends on this choice. The design is not blocked.

## Possession coverage funnel

The script `scripts/possession_coverage_funnel.py` reads only disposition and reconciliation ledgers, with no outcomes. It shows where possessions are lost relative to an EPM-scale history. The targets of about 19–20 seasons and 4.2–4.9M rows are aspirational, and the estimand definitions differ from EPM.

| Stage, 16 registered seasons | Possessions |
| --- | ---: |
| Estimated in non-accepted games (accepted-game mean) | ≈54,900 |
| In accepted games | 3,926,675 |
| Parser exclusions (`pilot_excluded`) | 46,367 |
| Unresolved control | 1,184 |
| Multiple lineups: the #164 opportunity | 510,293 |
| #138 ownership exclusions | 34 |
| **Eligible stable-lineup rows, the current fit** | **3,368,797** |

Outside the registration, the unadopted #133 V3-path builds hold 258,535 accepted possessions for 2023–24 and 256,374 for 2024–25. Of those, 223,603 and 220,896 are stable rows. The #133 L8 verdict excludes them. 2017–18 (#163), 2025–26 (#166) and the near-threshold seasons (#162) have no registered row sets.

**Readiness toward EPM-scale history (Inferred from ledger counts).** On the registered seasons alone, #164 is the largest lever. At PR #180's 98.9% support rate, it would bring the fit to about 3.87M opportunities. Accepting the 2023–25 source under #133 would add roughly 0.51M accepted possessions, about 4.3–4.4M in total, which is within the aspirational band. 2017–18 and 2025–26 would each add roughly 0.25M. Every one of these remains conditional on its own registered validation. Missing games and parser exclusions together are about 2.5% of the total and are not worth chasing first.

## Readiness matrix (incremental)

| Use | Ready now | Blocking gap | Optional refinement |
| --- | --- | --- | --- |
| EPM-style RAPM targets, historical | 15/16-season stable-lineup inputs, verified and reproducible | #168 reliability and the remaining contrasts | #164 representation, 2017–18 |
| EPM-style modern and current | 2018–23 only | #133 source acceptance, which gates #166/#167 | #165 fallback |
| SPM / EI priors (#169) | — | #168 pinned label artifacts with audited receipts (note 3) | Skills-trained variant |
| DARKO (#45) inputs | Box panels for 16 seasons that pass box-v1 | Daily as-of availability via #55/#170 | Multi-lineup exposure |
| LEBRON (#46) inputs | Same as DARKO | Role/positional inputs not yet audited | — |

## Verification commands

```sh
uv run pytest -q tests/test_rapm_expanded_inputs.py tests/test_rapm_expanded_score.py tests/test_rapm_targets.py
uv run python scripts/possession_coverage_funnel.py data docs/research/expanded-rapm-cohort-v1.json \
  2023-24=issue-133-v2-rows 2024-25=issue-133-v2-rows
```

---

## Checkpoint 2 — Independent cross-model audit (`8318450..f55e54f`, 2026-11-30)

Fresh-context independent audit by Gemini 4 Neon (distinct model family from the Codex and Claude Code implementers) in an isolated worktree off `origin/main` (`f55e54f`), covering the 49 PRs merged after Checkpoint 1 (`bbd6426`, `#185`; 50 since `8318450`): `#164` (`#180`, `#202`), `#168` (`#200`, `#201`), `#169` (`#204`, `#205`, `#206`, `#209`), `#162` (`#189`, `#210`), `#170` (`#203`, `#208`), `#215`/`#230–#232` (`#229`, `#234`), `#223` (`#235`, `#238`, `#261`), `#221`/`#248–#250` (`#252`, `#270`), `#217`/`#244` (`#236`, `#251`, `#271`), and `#253`–`#259` (`#258`, `#260`, `#262`–`#265`, `#267`, ADR-0048/0049). **Evidence class:** Original engineering / Experimental. No new outcome season and no unpinned EPM values were opened.

### Verdict (Checkpoint 2)

**No blocking correctness, temporal-leakage, or EPM-isolation defects.** All 15 verified receipt, manifest, and Parquet SHA-256 digests matched byte for byte on disk; Checkpoint 1 Note 2 (`event.parquet` digest verification in `src/bil/models/rapm/expanded_inputs.py:129`) is confirmed resolved; static AST verification confirmed zero `epm_agreement` imports across all non-diagnostic modules in `src/bil/`; and six new adversarial leakage/late-parent regression tests pass (`tests/test_audit_checkpoint2_lineage.py`). Two non-blocking durability notes are recorded below.

### Artifacts & receipt pins verified on disk

| Workstream / PR | Published artifact / receipt verified | SHA-256 verification | Execution commit reachability |
| --- | --- | --- | --- |
| `#168` (`#201`) | `docs/research/expanded-rapm-modern-receipts-v1.json` | Match (`87b3858d…03f6`) | Earlier commits covered by ADR-0046 `replay/` tags |
| `#164` (`#202`) | `rapm_targets/issue-164-matched-heldout-5d9bef7/score.json` | Match (`c68c86a1…b1f3`) | `5d9bef725e41` off-`main`, preserved by `replay/5d9bef725e41` |
| `#215` / `#230–#232` (`#234`) | `final_rapm_history/issue-230-preflight-v1/capacity.json`, `issue-230-candidate-v1/selection.json`, `outer/index.json` | All 3 match (`54298886…`, `569f2e83…`, `85f5b617…`) | All 5 execution commits (`9a4b6445`, `ecf0ec18`, `19547fb2`, `5e21d734`, `7b56909d`) reachable on `origin/main` |
| `#223` (`#261`) | `final_rapm_history/issue-223-context-v1/{index,possessions,players,games,rating-stability}.json` | All 5 match (`1cc35017…`, `4c0169c7…`, `0b61cbe3…`, `64a73001…`, `5b4e656c…`) | All 3 execution commits (`d5967851`, `44021ffb`, `ceaffb5b`) reachable on `origin/main` |
| `#221` / `#249–#250` (`#270`) | `tracking_spm/issue-249-shrinkage-v2/{index,scores}.json` | Both match (`a67239da…`, `cedd9a91…`) | Both commits (`7a972d89`, `d3c52b1a`) reachable on `origin/main` |
| `#244` (`#271`) | `skill-age-era/issue-244-v1/{manifest.json,player-origins.parquet,league-opportunities.parquet}` | All 3 match (`0324a0a5…`, `1cf8a886…`, `124fd205…`) | `23168df8312b` reachable on `origin/main` |
| `#253` / `#259` (`#265`, `#264`) | Reported counts & ADR-0049 rulings verified | Merged cleanly (`5e65de3`, `7cc6412`) | `d4f80ec2c3a9` and `362a3f0a6643` off-`main`, no `replay/` tag (Note 1) |

### Adversarial leakage & lineage counterexamples (`tests/test_audit_checkpoint2_lineage.py`)

| Counterexample | Target module | Observed result |
| --- | --- | --- |
| Static AST scan for `epm_agreement` imports outside `epm_agreement.py` | All `src/bil/**/*.py` | Pass (`0` offenders) |
| Append future games (`+1` and `+30` days, extreme stats, new player) to `#244` panel | `bil.models.skill_age_panel.panel_days` | Pass (earlier `PanelDay` rows, counts, ages, statuses, and league totals identical; `conflict`/`missing` fail closed to `NaN`) |
| Inject prior-season row dated `>= min(current)` | `bil.models.skill_age_panel.panel_days` | Pass (raises `ValueError`) |
| Strict `age_at_origin` with `known_at > origin` and naive `origin` timestamp | `bil.data.player_identity.age_at_origin` | Pass (raises `IdentityError` in both cases) |
| Apply future-effective and late-available `RosterEvent` rows against an earlier origin | `bil.models.availability_minutes.roster_at` | Pass (`RosterAt.members` unchanged) |
| Missing fold and `cutoff > opening` in `#250` tracking score verification | `bil.models.tracking_shrinkage_score._verify` | Pass (raises `ValueError` in both cases) |

### Non-blocking notes (Checkpoint 2)

1. **ADR-0046 replay tags missing for two squash-merged commits:** `d4f80ec2c3a9` (`#253` run4) and `362a3f0a6643` (`#259` build-equivalence counts) are not ancestors of `origin/main` and do not yet carry `replay/<12-hex>` tags. Tag them under ADR-0046 before deleting their feature branches. (`5d9bef725e41` already carries `replay/5d9bef725e41`, and all merge-preserved Codex execution commits from `#234`, `#261`, `#270`, and `#271` are directly reachable on `origin/main`.)
2. **`#164` protocol digest drift on `main`:** `docs/research/multi-lineup-action-exposure-protocol.md` hashes to `74787c13e505…` on `main` vs. `cbf1df95…` cited in `docs/research/multi-lineup-heldout-results.md` (from PR `#180` before merge). Because `#164` retained the stable-lineup reference, no promoted artifact depends on it.
3. **Checkpoint 1 Note 2 closed:** `bil.models.rapm.expanded_inputs._load_registered_season` (`line 129`) now verifies both `event.parquet` and `possession.parquet` against the pilot manifest before calling `_excluded_control_keys` (`line 147`).

### Updated coverage and R2 reuse readiness matrix (2026-11-30)

| Downstream use | Ready now (verified) | Blocking gap | Optional refinement |
| --- | --- | --- | --- |
| **EPM historical targets, SPM & final RAPM** | 15/16-season stable-lineup targets (`#168`), raw-box SPM (`#30`/`#169`), fixed `W2` + rolling context (`#215`/`#223`), box-only defense (`#221`/`#270` retained box) | Complete active Codex trials (`#218`, `#222`/`#243`–`#246`, `#224`/`#239`–`#240`) and `#226` candidate freeze | `#162` near-threshold playoffs, `#163` 2017–18, `#257` rebounding/speed tracking |
| **EPM modern & live possessions** | `#43` atomic daily refresh, `#44` box-only shadow, `#255` 14-day latency monitor, `#256` weekly mirror captures, `#259` V3-shot build equivalence (ADR-0049) | `#133`/`#191`/`#219` V2-free modern source (Stage R awaits Shufinskiy `liveData`; `#253` proved V3-only `<97%`) gating `#166`/`#167` | `#266` deferred `v3-native-2` fallback, `#165` multi-source fallback |
| **DARKO (`#45`) reusable inputs** | 15+ season box panels, `#217`/`#244` verified birthdate ledger & dated age/league-era panel (`93.8%` verified across 726,405 player-origins), live `#55` availability & `#256` weekly roster census | `#170` availability-aware minutes benchmark (accumulating `#55` dates) and `#228` R1++ go/no-go authorization | `#222`/`#243` age/era skill curves |
| **LEBRON (`#46`) reusable inputs** | Same verified box, age, and stable-lineup possession foundation as DARKO | Role/archetype and luck-adjusted on-court specification not yet started (held behind `#212`/`#228`) | Defensive tracking aggregates once modern lineage qualifies |

*`#171` remains `in progress` for its final acceptance pass after `#226` freezes the R1++ candidate and any admitted `#133`/`#191` modern source lands.*

```sh
uv run pytest -q tests/test_audit_checkpoint2_lineage.py
```

## Final checkpoint — frozen historical candidate (2026-12-01)

This checkpoint covers the candidate selected in #226, the preceding historical experiments, and #227's post-freeze diagnostic. The audit used main at `af8c44d11a7169e81850fa2024cd40e1fea61916` and the authentic execution commits for archived scorer replays. No modern on-court path has been admitted to this candidate. Any future admitted source or change to its availability clock requires its own audit before reuse.

### Receipt and chronology checks

| Evidence | Independent check |
| --- | --- |
| #243 next-game age and era | All three published inner, outer forecast index and scoring SHA-256 digests matched. Both-season forecast checking precedes target loading and scoring in the merged implementation. Retain frozen Skills. |
| #218 EI shrinkage and cold prior | The forecast index, score receipt and both K0 target digests matched. Re-scoring under `564865c54d8323f52e8b9a29d7a17e0fc5965102` changed only three elapsed-time fields. Both arms retained the incumbent. |
| #239 historical Skills context | The forecast index and score receipt digests matched. Re-scoring under `5a5e77a6f1cfc8b15fc7bc6e7a1811d0563721ba` changed only elapsed time. Opponent context qualifies for #240 once its availability prerequisites are met. |
| #226 frozen candidate | Replayed the validation receipt byte for byte, verifying the manifest and all seven private pins. All four #129 versus #218 numerical parity gaps were exactly zero. The archive binds the existing #39 calibration and #129 daily reference. |
| #227 external diagnostic | The diagnostic receipt replayed byte for byte. The verifier checks the frozen #226 manifest before reading rating captures. The repository isolation test passed, and the archived comparison remains non-gating. |

ADR-0046 replay tags now preserve the earlier #253 and #259 execution commits (`replay/d4f80ec2c3a9` and `replay/362a3f0a6643`) and the #218 and #239 execution commits (`replay/564865c54d83` and `replay/5a5e77a6f1cf`). The three #243 execution commits are ancestors of main. The earlier #164 documentation digest drift remains recorded at Checkpoint 2 and does not affect the selected candidate.

### Direct historical gate checks

Candidate minus reference on the common 2023–25 regular-season population. The scorer first verified the full #218 forecast archive. Possession comparators were joined by unique game ID and possession sequence to SHA-pinned #36 predictions and the same eligible outcome keys. The home-court comparator used #39's frozen calibration on the same 2,455 official games. Intervals use 2,000 paired draws over games or Monday-start weeks with seed 218.

| Comparison | Matched denominator | Delta | Game 95% CI | Week 95% CI |
| --- | ---: | ---: | ---: | ---: |
| Possession MSE vs zero-prior W2 | 418,479 | −9.7167 | [−11.2145, −8.1917] | [−11.4233, −8.0902] |
| Possession MSE vs SPM-only | 418,479 | −14.9551 | [−17.4260, −12.5926] | [−16.9227, −13.0651] |
| Margin RMSE vs home court | 2,455 | −1.6438 | [−1.8701, −1.4228] | [−1.8750, −1.4175] |
| Win log loss vs home court | 2,455 | −0.08149 | [−0.09405, −0.06943] | [−0.09394, −0.07017] |

The #226 validator previously decided team parity using the week interval alone. G4 requires both game and week intervals. Regression tests reproduce that case and cover non-finite parity inputs. The corrected check reproduces the published Tier A parity booleans and the exact #226 receipt. Tier A calibration still fails with slope **1.2521** against the **[0.85, 1.15]** band.

### Reuse disposition

| Use | Verified scope | Remaining dependency |
| --- | --- | --- |
| Historical EPM reference | The frozen #226 candidate reproduces its Tier A results. The matched possession and home-court comparisons above support that historical scope. | G4 calibration failure and unavailable Tier B and Tier C evidence continue to govern live readiness. |
| Modern EPM on court | The source and shadow infrastructure in Checkpoint 2 remains available for its registered scope. | #166 and #167 require admitted modern possession inputs. #170 requires eligible as-of availability and roster coverage. |
| Historical DARKO and LEBRON inputs | Earlier audited box, age and stable-lineup inputs remain eligible within their individual evidence and timing limits. | The #228 maintainer decision governs R2 implementation. Prospective uses need independently eligible inputs. |

This closes the post-freeze audit of the selected historical candidate. See the [R1++ readiness review](r1pp-readiness-audit.md) for the outstanding promotion and R2 decisions.
