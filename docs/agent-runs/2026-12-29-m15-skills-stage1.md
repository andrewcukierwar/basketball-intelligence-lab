# Agent run: Stage 1 of the skills challenger

- **Date:** 2026-12-29
- **Status:** Awaiting review
- **Related issues:** #1031, #1038
- **Branch:** `claude/issue-1031-skills`

## Objective and authorized scope

Delivery 2 of [the plan](../research/m15-skills-challenger-plan.md): one forecast model per skill, registered before scoring. No rating, no game model, no live job, no change to APEX.

## Work completed

- `src/bil/models/skills_1031.py`, `scripts/m15_skills_stage1.py`, `tests/test_skills_1031.py`.
- [Results](../research/m15-skills-stage1.md): 27 of 28 skills pass on 2018–21; 25 of 28 intervals also exclude zero on 2021–24.

## Key decisions and discoveries

- One search over both clocks replaces the choice between two. Registered on #1031.
- Three-point % allowed fails and uses its control.
- Shawn Marion is in two games on December 19, 2007, because the end of one was replayed in March 2008. The runner keeps his full game.

## Verification performed

| Check | Actual result |
| --- | --- |
| `pytest`, in five parallel parts | 5,561 passed, 6 skipped |
| `ruff check`, `ruff format --check`, `mypy src` | Pass |
| Later games altered on real data | Earlier forecasts change by rounding only |

## Blockers and remaining risks

- Better skills may not improve margins. The thin slice tests that next.
- 2024–25 onward is closed; the runner refuses it.

## Next actions

Register the thin slice on #1038: a linear prior, a weekly prior-centered RAPM, and conditioning against the plain sum on 2018–21.
