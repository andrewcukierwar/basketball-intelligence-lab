# Agent run: Current PULSE Kalman filters and synthetic gate (#360)

- **Date:** 2026-12-08
- **Status:** Blocked: synthetic gate criterion 3 failed, so a maintainer decision is needed
- **Related issues:** #360 (parent #357; spec #358; downstream #361)
- **Branch / commit / PR:** `claude/issue-360-current-pulse`; gate run at `92d59fb`; PR to follow

## Objective and authorized scope

Build Current PULSE per spec §3.5–§3.7. The spec requires the §3.7 synthetic recovery gate to pass before any full-history fit, and if it fails, #360 stops and reports.

## Work completed

- `src/bil/models/pulse/kalman.py`: the diagonal, dense and active-cohort block filters, and `fit_theta`, the diagonal MLE.
- `src/bil/models/pulse/synthetic.py`: the §3.7 synthetic world.
- `tests/test_pulse_kalman.py`, 8 tests:
  - block equals dense;
  - a hand-computed scalar update;
  - lazy drift against per-date drift;
  - eviction and capped re-entry;
  - append invariance for the diagonal and block filters;
  - fixed parameters;
  - seeding.
- `scripts/pulse_kalman_gate.py` writes `docs/research/pulse-kalman-gate-v1.json`, and [pulse-kalman-gate.md](../research/pulse-kalman-gate.md) reports it.

## Key decisions and discoveries

- **Gate results.** Criteria 1, 2, 4 and 5 pass. Criterion 2 is vacuous, because no evicted player re-enters in the specified world. Criterion 3 fails: the diagonal MLE's 95% profile intervals exclude the true q_O (LR 7.6) and Q_off,O (LR 4.4).
- **Cause.** The exact filter's likelihood prefers the truth, while the diagonal filter's prefers θ̂. The failure is therefore bias from the diagonal approximation, not optimizer noise.
- **Optimizer fixes.**
  - The first gate attempt showed a false pass, with negative profile LRs. L-BFGS-B was stopping after 5 iterations because the relative tolerance acted on the large constant part of the log-likelihood.
  - Fixed by offsetting the objective by its starting value.
  - Profiles now take the best of three starts.
- **Joint absorption.** Absorbing a game's observations jointly is exact and fast: a block pass over 120k observations takes 11 s.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | All passed at `92d59fb`, including 8 new tests |
| `ruff check`, `ruff format --check`, `mypy src` | Pass |
| Gate, seed 2023 | Criteria 1, 2, 4 and 5 pass; criterion 3 fails; 933 s |
| Independent review (Opus, high effort) | No implementation bugs. One doc blocker, criterion 2 being vacuous, now fixed. The reviewer's 5-seed rerun confirms systematic diagonal bias; criterion 3 fails on 3 of 5 seeds. |

## Blockers and remaining risks

- **Criterion 3.** Choosing a fix is a methodology change to a preregistered spec, so it needs a maintainer decision. The options are in the report: an exact-filter MLE on a reduced window; an amended criterion with diagonal pseudo-parameters; or a new likelihood approximation.
- **Not started:**
  - the rolling prior (§3.5), which needs per-game shot-zone counts from the shot-detail archives, as in `lebron.roles.load_player_games`, regular season only;
  - the stint panel loader, which needs game ids and possession order from `xpm-possessions-v2`;
  - μ_d and h;
  - the real-data θ fit;
  - the outputs.
- Only one seed was committed. The reviewer's five-seed scratch runs are summarized in the report.

## Next actions

1. The maintainer chooses a criterion-3 remedy. Then rerun the gate and proceed to the rolling prior, the stint panel, θ and the build.
2. #361 can freeze Season PULSE independently only if the maintainer agrees to split its freeze; otherwise it waits for #360.
