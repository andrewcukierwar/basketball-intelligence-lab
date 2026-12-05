# Agent run: LEBRON agreement fixes and test gaps (#383)

- **Date:** 2026-12-05
- **Status:** Completed
- **Related issues:** #46, #318, #375, #383
- **Branch / commit / PR:** `claude/issue-383-lebron-agreement-fixes`; PR to follow.

## Objective and authorized scope

The maintainer asked for the new LEBRON issues filed by a Gemini review to be worked autonomously. #383 covers:
- Spearman tie handling
- a like-for-like LA-RAPM comparison
- `agreement.py` hygiene
- the 2026 as-of vs descriptive correlation in the #316 summary
- next-season RMSE in the validation note
- the listed unit-test gaps

## Work completed

- **`src/bil/models/lebron/agreement.py`:**
  - Average-rank Spearman (`scipy.stats.rankdata`).
  - `_quote()` for parquet paths.
  - Duplicate HTML headers are suffixed (`x`, `x.1`), so rows are no longer dropped.
  - `--static` and `--data-root` arguments; the default is the newest `live/<date>/static`.
  - A Basketball-Reference → NBA id crosswalk extended from every snapshot table that carries both ids.
  - Zero-prior end-of-season ridges for 2020–21 and 2021–22, using the frozen zero-prior λ, half-life and variant A targets. These feed a new `la_rapm_vs_zero_prior` block.
- **`src/bil/models/lebron/box_prior.py`:** `asof_last_vs_descriptive_r` now reports both `classic_ii` and `2026_ii`. `lebron-box-prior-v1.json` was regenerated from build v3; only that key changed, and the classic values are identical.
- **Docs:**
  - `lebron-validation.md`: next-season weighted RMSE table and the revised agreement figures, with a note on what changed since #375.
  - `lebron-box-prior.md`: the as-of line now covers 2026.
- **Tests (+16):**
  - Agreement: ties, duplicate headers, crosswalk, snapshot discovery, freeze guard, `zero_prior_ratings`.
  - RAPM: variant A takes offense from the shooter fit and defense from the team fit; `select_half_life`.
  - Box prior: `fit_ridge` with α > 0 and uneven weights against the closed form; `evaluate()` with models; padding (iv) blanks.
  - Validation: `Rater` cache isolation, `select_zero_lambda`, `zero_prior_label`, `next_season`.

## Key decisions and discoveries

- **LA-RAPM.** Against the like-for-like zero-prior ridge, `classic` agreement with published LA-RAPM rises from r_total 0.49 to 0.72 (0.89 in 2020–21, 0.59 in 2021–22), with matching scale (SD 1.11 vs 1.16). Published LA-RAPM behaves like a prior-free single-season RAPM. The weak #375 figure was a comparison mismatch, not a #317 defect.
- **Crosswalk.** The as-published comparison grows from 3,694 to 3,888 player-seasons. Headline r values move by at most 0.01 (as-published `classic_A` offense 0.94 → 0.93).
- **Spearman.** Average ranks change Spearman only in the third decimal.
- **Next-season RMSE vs r.** The `classic` zero prior has the lowest RMSE, because the label is itself a shrunk zero-prior ridge. The `classic` prior arms have the highest RMSE, because of their wide spread. r stays the ranking measure.
- **Not run.** No 2023+ result was rerun or used. Every change is diagnostic or a test.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | 1162 passed, 3 skipped |
| `ruff check .`, `ruff format --check .`, `mypy src` | Pass |
| `python -m bil.models.lebron.agreement` | Regenerated `lebron-agreement-v1.json` in about 20 s |
| Half-life test robustness | Short half-life wins for seeds 5–9 |
| Independent review | Opus subagent, high effort: no blockers; non-blocking fixes applied (stale count, wording, docstring, a `zero_prior_ratings` test, unused constant) |

## Blockers and remaining risks

- The 2021–22 LA-RAPM snapshot predates the Finals, which may explain that season's lower agreement.

## Next actions

- Review and merge. Then #381 (fixed-α ridge and the scoring level), #382 (upstream role, box-prior and luck defects), and #384 (experimental scaled boxPIPM).
