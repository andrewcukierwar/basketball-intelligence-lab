# Agent run: xPM RateBook weighting, causal stability anchor and inner-fold report (#426)

- **Date:** 2026-12-09
- **Status:** Awaiting review
- **Related issues:** #426 (parent #350); feeds #428
- **Branch / commit / PR:** `claude/issue-426-xpm-stack-fixes`, build code commit `b70ecf3`

## Objective and authorized scope

Fix the #426 bugs (RateBook weights, the non-causal stability anchor and the inner-fold report), recheck the pre-2023 γ and γ′, fill the empty table in `xpm-stack.md` and add tests.

## Work completed

- `stack_build.RateBook.at`: the μ_k and standardization weights follow the league reference. Window minutes are used when the window is live, previous-season minutes otherwise.
- `stack.lagged_anchors`, `fit_parents(anchors=...)` and `select_ridge(anchors)`: the ridge parent dated t is anchored on the plain parent dated t−1. `fit_stack_family` uses this.
- `stack_run.inner_fold_report`: "possession-tuned" uses the plain parents, and `margin_mse_poss_ridge` is reported separately.
- Four new tests, with `select_ridge`'s test updated. The RateBook test was confirmed to fail on the old code.
- Spec §3.6 and §3.8 amendments (Original, dated). `xpm-stack.md` now has the filled 2022-parent table, the inner-fold correction and the "#426 revision" section. Added `docs/research/xpm-stack-v3.json`.
- Private build `xpm-stack-v3`, made at `b70ecf3` on v2's unchanged inputs, so its effects are isolated.

## Key decisions and discoveries

- **Lagged anchor rather than dropping the ridge.** It keeps the preregistered remedy's form (a ridge, the same grid and the same folds) and makes it causal.
- **The v2 monotone κ was an artefact.** With the causal anchor, κ is interior: 1 for most arms, 10 for `w2-50`, 100 for `raw` and 0 for `stack-poss`. The ridge gain is 0.010 margin MSE, against v2's apparent 0.29.
- **No arm passes the stability rule after the ridge.** For `xpm` the only failure is `B90_D`, which is near zero and flips. This is reported, not retuned.
- **γ = 0 in every arm, and the unconstrained estimates are more negative.** γ′ rises about 20% (`xpm` 27.4 → 33.9).
- **The 2022 ridge parent now differs from the plain one**, so the 2023+ ratings of the ridge arms change. They are scored only in #428.

## Verification performed

| Check | Actual result |
| --- | --- |
| `pytest tests/test_xpm_stack.py tests/test_xpm_forecast.py tests/test_xpm_validation.py` | Passed (55) |
| ruff check, ruff format, mypy src | Clean |
| Stack build on v2 inputs | 13,208 in-season γ games. Margin-tuned MSEs match v2 exactly, as expected, because the Grams are unchanged. |
| Freeze hashes | Only the historical `xpm-freeze-v1` hashes the stack files |

No 2023+ outcome was scored.

## Blockers and remaining risks

- The stability rule still triggers after the remedy. The spec allows no other remedy, so #428 reports both weight sets.

## Next actions

- Independent review, PR and merge. #428 rebuilds the stack (as `xpm-stack-v4`) on the #425 and #427 inputs.
