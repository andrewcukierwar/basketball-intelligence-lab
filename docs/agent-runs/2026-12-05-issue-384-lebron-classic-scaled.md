# Agent run: scaled boxPIPM prior for `lebron-classic` (#384)

- **Date:** 2026-12-05
- **Status:** Awaiting review
- **Related issues:** #46, #316, #318, #381, #382, #384
- **Branch / commit / PR:** `claude/issue-384-classic-scaled`, stacked on #382's branch; PR to follow after #388 merges.

## Objective and authorized scope

The last of the new LEBRON issues the maintainer asked to have worked autonomously (scope: optional). #384 asks for:
- an Experimental `classic_scaled` arm whose two multipliers are fit on pre-2023 #28 targets
- an evaluation on development folds, including whether the padding ordering changes
- falsification: if scaling does not materially close `classic`'s gap to `2026`, record the negative result and do not promote the arm

## Work completed

- **`src/bil/models/lebron/classic_scaled.py`:**
  - The `build` command writes a derived prior: v3's classic columns times per-season (s_off, s_def), dated like the `2026` ridge. The `2026` columns are copied.
  - The `evaluate` command runs the #316 target folds and #381's forecast design for scaled and unscaled `classic`, plus the gap to `2026`.
- **`upstream.summarize`:** generalized with contrasts, a base set and arm keys per set. #382's call is unchanged.
- **`tests/test_lebron_classic_scaled.py` (3 tests):** the slope; dating, with no forward origin and a guard against origins after 2022–23; scaling only the classic columns.
- **Docs:** `docs/research/lebron-classic-scaled.md` and its JSON.

## Key decisions and discoveries

- **Fitted scalars.** s_off is 0.54–0.77 and s_def 0.19–0.29. On the target folds, the scaled classic prior moves from worse than zero to better than zero on both sides.
- **Forecasts.**
  - Scaling improves `classic` by 0.9–1.7 overall, and by 1.8–3.9 in the first two weeks.
  - It closes only 13% (frozen λ) to 24% (fixed α) of the gap to `2026`. Falsification: the arm is not promoted.
- **Padding.** After scaling, (i) is level with (ii) except in the first two weeks. (ii)'s classic advantage was mostly from shrinking the over-dispersed prior.
- **Not run.** M11 benchmark metrics: those periods are post-freeze, and this arm is not frozen.

## Verification performed

| Check | Actual result |
| --- | --- |
| Tests | New tests pass; the full suite runs before the PR |
| `classic_scaled build` / `evaluate` | Build in seconds; evaluation about 6 minutes; wrote `lebron-classic-scaled-v1.json` |
| Independent review | Pending |

## Next actions

- Rebase onto main after #388 merges, run the full checks, open the PR, review and merge.
- A maintainer decision on a reference v3. Candidates: #381's fixed α and recent level, #382's model-row p̂, and this scaled classic prior.
