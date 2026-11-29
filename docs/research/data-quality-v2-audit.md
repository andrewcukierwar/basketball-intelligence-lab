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
