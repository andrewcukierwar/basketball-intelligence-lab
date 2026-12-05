# Agent run: LEBRON fixed-α penalty and possession level (#381)

- **Date:** 2026-12-05
- **Status:** Completed
- **Related issues:** #46, #317, #318, #381; feeds #384
- **Branch / commit / PR:** `claude/issue-381-lebron-fixed-alpha`; PR #387.

## Objective and authorized scope

This run takes #381, one of the new LEBRON issues the maintainer asked to have worked autonomously. Acceptance criteria:
- A fixed-α ridge option.
- Early-season cutoffs in the forward-chaining selection.
- A check that early-season movement away from the prior stays bounded.
- A possession level decoupled from the 10-year window.
- A joint check of (α, half-life) on pre-2023 folds.
- Tests.

Falsification: if fixed α does not improve development MSE, keep the v2 reference.

## Work completed

- **`src/bil/models/lebron/rapm.py`:** `fit_window(..., penalty="fixed")` adds the Experimental fixed α (α = `lam`). The default `"scaled"` (S8, α = λ·Σw/2) is unchanged.
- **`src/bil/models/lebron/penalty.py`:** the development experiment.
  - Exact ridge solves: one Cholesky factorization per α on the window's centered normal equations.
  - Cutoffs at days 0/1/3/7/14, then every 14 days, scoring every regular-season development possession once.
  - Fixed and scaled penalty families, and four levels.
  - Selection on seasons up to 2019–20, comparison on 2020–23 with game-clustered intervals.
  - A table of movement from the prior by day of season, and a joint half-life × level check for 2026.
- **`tests/test_lebron_penalty.py` (6 tests):**
  - The exact solve matches `rapm.fit_window`.
  - Doubling the data moves ratings under a fixed α but not under the scaled α.
  - Hold-outs score each regular-season possession once, after its cutoff and before `DEV_END`.
  - The recent level.
  - `fit_window`'s `penalty` option.
- **Docs:** `docs/research/lebron-penalty.md` and `lebron-penalty-v1.json`. The caveat in `lebron-rapm.md` now links to them.

## Key decisions and discoveries

- **Both configurations choose fixed α = 3,000** on the selection seasons, an interior value.
- **Test seasons, possession MSE (fixed minus frozen):**

  | | `classic` | `2026` |
  | --- | --- | --- |
  | Overall | −2.97 [−4.10, −1.86] | −0.14 [−0.29, −0.002] |
  | First two weeks | −21.6 [−31.9, −11.1] | inconclusive |

- **Day 1 in `classic`.** The frozen penalty moves players by up to 17–27 points per 100 possessions; the fixed α moves them by at most 0.6.
- **Level.** A recent level (30- or 90-day half-life) improves both configurations by 2.0–2.7.
- **Half-life.** Still flat (within 3.1 MSE across 180–1,460 days). #381's claim of 3–9 points of intercept lag is not supported; it is at most about 1.2.
- **Reference unchanged.** Changing the reference method would need a maintainer decision, a new freeze and a new validation run, so it is proposed as a follow-up and not done here (project plan rule 3).
- **Different forecast design from #317.** The experiment uses its own cutoff and hold-out design, not #317's monthly 30-day forecasts, so its MSE values are not comparable with #317's selection tables.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | 1169 passed, 3 skipped |
| `ruff check .`, `ruff format --check .`, `mypy src` | Pass |
| `python -m bil.models.lebron.penalty --half-life-check` | Completed in 996 s; wrote `lebron-penalty-v1.json` |
| Independent review | Fresh Opus subagent, high effort: no blockers. Non-blocking points addressed in the docs (prior-arm centering, `2026` equivalence, half-life wording, skipped seasons, Day-4 mapping, criterion mapping) |

## Blockers and remaining risks

- **Criteria mapping.** Early cutoffs (criterion 2) are a new module, not a change to `rapm.select_lambda` (rule 3). The tests are in `tests/test_lebron_penalty.py`; `select_half_life` and variant A were covered in #383.
- **Hashes.** `rapm.py`'s `code_sha256` no longer matches the `lebron-rapm-v2` manifest; rebuild or replay that build from `96a711e`. Under `penalty="fixed"`, `fit_window`'s `lam` argument is α itself.

- **The 2020–23 test seasons are not fresh.** They were part of #317's own λ selection, which, if anything, favors the frozen arm.
- **Replay guard.** `rapm.py`'s hash changes, so #318's `evaluate` guard will refuse to run on this commit. A replay should use `96a711e`, as noted in the validation gaps report.

## Next actions

- Review and merge.
- A maintainer decision on a v3 reference: fixed α for as-of fits and a recent level, with a new freeze and validation.
- #384 can use `penalty="fixed"` for its scaled-boxPIPM arm.
