# Agent run: M11 final supplement v1 (#520)

- **Date:** 2026-12-11
- **Status:** Awaiting review and merge (see the PR)
- **Related issues:** #520, #349 (ADR-0072), #48
- **Branch / commit / PR:** `claude/issue-520-m11-final-supplement`. The runner is at `a6945a3` and `240aac0` (review fixes). The published JSON was produced at `240aac0`, and it is identical to the `a6945a3` run apart from `binding` and the added check count.

## Objective and authorized scope

The maintainer asked Claude to tackle #520 autonomously. #520 closes the adversarial-review findings on the M11 final study. The frozen study and freeze had to stay available, and the corrections had to ship as a versioned supplement.

## Work completed

- **Runner.** `src/bil/evaluation/m11_final_supplement.py` is new; `m11_final.py` is untouched. It:
  - binds the frozen outputs by hash;
  - reproduces their scores;
  - computes residual, rating and prediction correlations and disagreement by regime and role, including the playoffs;
  - computes common-panel year-to-year stability;
  - runs the playoff projected-game ensemble tests and game-error correlations, with fixed weights and heads;
  - records the ARC v2 mechanism correction;
  - runs offense and defense component swaps into `darko_dpm` and `epm_v2`, overall and by regime.
- **Tests.** `tests/test_m11_final_supplement.py`, 6 tests.
- **Docs.**
  - `docs/research/m11-final-supplement-v1.json` and `.md`;
  - links and "superseded" notes in `m11-final-comparative-study.md`;
  - ADR-0073.

## Key decisions and discoveries

- Every #520 reviewer number reproduced exactly.
- The historical `signal_correlation` field equals the recomputed full-prediction correlation (max gap 8.9e-16).
- Residual correlations are at least 0.998, so they cannot measure diversity.
- LEBRON's stability lead was a pool artefact: its pool had 2,051 to 2,154 players against a common panel of 507 to 517.
- The defensive component swaps show the frozen study's defense finding was overstated.
  - With DARKO as the reference, only `xpm` and `arc` defense improve it in both cohorts.
  - With EPM v2 as the reference, only `xpm` in Gold does.
  - The robust reading is that DARKO's defense is the weak component.
- Offense shows larger rating disagreement in points than defense, even though its correlation is higher.
- The xPM substitution check in the issue was **not** reproduced. The doc records it as reported.

## Verification performed

| Check | Actual result |
| --- | --- |
| `ruff check .`, `ruff format --check .`, `mypy src` | Pass |
| Full `pytest -q` | 1687 passed, 3 skipped |
| Independent review (fresh Opus `Explore` agent, diff `9637217..85294be`) | No code bugs or leakage. It independently matched all 1,188 frozen regime entries. One blocker (truncated Silver swap table) and one borderline item (the defense recommendation held only against DARKO). Both were fixed, along with its overstatement and binding items. |
| `pytest tests/test_m11_final_supplement.py tests/test_m11_final.py` | 16 passed |
| Supplement score reproduction | 100 checks, max gap 3.6e-12 |
| Historical field reproduction | 22 regime blocks (regular season and playoffs), max gap 8.9e-16 |
| Runtime | 46 s, 1.7 GiB peak |

## Blockers and remaining risks

- Every analysis is post hoc on inspected cohorts.
- The playoff week intervals are unreliable (9 to 20 weeks).

## Next actions

- After merge, M12 (#48) should use the supplement's §6 interpretation.
