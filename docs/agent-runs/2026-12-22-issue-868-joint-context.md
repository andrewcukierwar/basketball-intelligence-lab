# Agent run: BIL-Joint Context (#868)

- **Date:** 2026-12-22 · **Scope:** #763, #863; offline only. No 2026–27 data, promotion or enrollment.
- **Branch:** `codex/issue-868-joint-context` · `c6946dfc` model and protocol, `f59af710` DEV seal and scoring revision.
- **Outcome:** Stronger retrospective T−30 forecast, same player model. [Report and replay commands](../research/m12-bil-joint-context.md), ADR-0099.

## Work and decisions

Reviewed #863 and #867 first. Kept the coupled daily estimator. Added seeding pressure, reliance on uncertain players and projected workload increases to the game forecast. Raw linear race leverage and longer rotation history were weaker on DEV. Locked one formula after development through 2022–23; no retuning. Private outputs on the artifact volume in `joint-lab/{dev,stress}`.

## Checks

- Opus 5.6 High pre-score review cleared `e5780f62..f59af710`, independently reproduced all DEV forecasts and checked 200 feature calculations. Its suggested synthetic Stress replay test was added after scoring without changing `src`.
- `ruff check .`, `ruff format --check .`, `mypy src` passed. `python -m pytest -q` in four file shards: 4,338 passed, 3 skipped before the additional test. `python -m pytest -q tests/test_bil_joint_context.py`: all six passed after it.
- Locked Stress: DEV drift and v10 gap both 0. RMSE change −0.0216 [−0.0371, −0.0071] against #863, log loss −0.00079; all six #723 gates passed. Closing-line diagnostic inconclusive.

## Limits and next step

DEV selection, prior Stress exposure and private ratings first pinned here constrain the claim. Maintainer to consider `joint_context` alongside `joint` before #864. Live work still needs #863's daily data path and retained projection history. No changes to the trial or freeze roster.
