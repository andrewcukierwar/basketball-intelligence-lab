# Agent Run Handoff — Issue #239 Historical Estimated Skills Context Study

- **Date:** 2026-11-30
- **Issue:** #239 (`[M4+] Register the historical Estimated Skills context study`, phase 1 of `#224`)
- **Branch / Worktree:** `antigravity/issue-239-historical-skills-context` (`/private/tmp/bil-antigravity-239`)
- **Executable Commit:** `5a5e77a6f1cfc8b15fc7bc6e7a1811d0563721ba`

## Work Done
- Implemented shared schedule/context state (`src/bil/models/skill_context_hist.py`), factorized daily fit/freeze runner (`src/bil/models/skill_context_run.py`), independent verifier & scorer (`src/bil/models/skill_context_score.py`), and synthetic tests (`tests/test_skill_context_hist.py`).
- Obtained independent pre-run review on `b89f44e`; resolved both blockers (date-filtered per-day box projection before daily freeze, plus schedule reciprocity/bundle cutoff/same-day poisoning unit tests) and committed `5a5e77a`.
- Executed `freeze_historical_context` (11.3 s; `index.json` SHA-256 `67dd87ea...`) and independent `score_historical_context` (4.9 s; `scores.json` SHA-256 `dc57746d...`) across 2023–24 and 2024–25.
- Published `docs/research/historical-skills-context-results.md` and `EXP-0031` in `docs/experiment-log.md`.

## Key Results & Decisions
- **Verdict:** **`eligible_for_240`** (primary gate passed decisively).
- `add_opp − recal` pooled normalized regular-season NLL: **−3.0358** (game CI `[−3.3733, −2.7116]`, player CI `[−3.3823, −2.7011]`, week CI `[−3.3184, −2.7275]`; 2023–24 `−3.0133`, 2024–25 `−3.0586`), `add_opp − agnostic` **−2.6509**, playoffs **−5.7052**, 11/13 statistics improved.
- `add_seasonality` extrapolated poorly (+28.90 regular); `add_rest` slightly hurt (+0.146); `add_team` (−0.076) and `add_designation` (−0.034) were null.
- Game-agnostic Skills/SPM and EI references remain unchanged; downstream rotation-aware `#240` remains blocked on `#170` availability/minutes.

## Verification
- `ruff format --check .`, `ruff check .`, `mypy src` (130 files), `pytest` (22 passed).
- Independent pre-run code review (`b89f44e`) and post-run report audit against `scores.json`/`index.json` completed before PR merge.
