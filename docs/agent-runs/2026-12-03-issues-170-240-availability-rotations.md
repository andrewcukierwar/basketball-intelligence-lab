# Agent Run Handoff — Issues #170 & #240 (Availability-Aware Minutes & Expected-Rotation Skills Replay)

- **Date:** 2026-12-03
- **Branch:** `antigravity/issues-170-240-availability-rotations`
- **Issues:** `#170`, `#240` (parent `#224`)

## Objective

1. **`#170`:** Wire and run the end-to-end availability-aware pregame minutes and matched frozen-EI team-outcome benchmark on the live 2026–27 `#55` cohort (`2026-11-27`–`2026-11-30`).
2. **`#240`:** Build and run the historical 2023–25 expected-rotation Estimated Skills replay on top of `#239`'s `add_opp` context model, comparing projected rotations against a separately labeled realized-minutes diagnostic on both conditional skill NLL and downstream frozen-SPM team outcomes.

## Work Done

- **Implemented `#170` runner & tests:** `src/bil/models/availability_170_runner.py`, `tests/test_availability_170_runner.py`, and report [docs/research/availability-minutes-benchmark-170.md](../research/availability-minutes-benchmark-170.md).
- **Implemented `#240` replay & tests:** `src/bil/models/skill_rotation_240.py`, `tests/test_skill_rotation_240.py`, and report [docs/research/skill-rotation-240-results.md](../research/skill-rotation-240-results.md).

## Key Verified Results

- **`#170` (2026–27 Nov 27–30 development cohort, `26` eligible games / `798` player rows):**
  - Coverage: **`25 / 26` (`96.2%`)** both-teams-usable games (`51/52` team-games, `0` unmatched report players, `0` unmatched movements).
  - Minutes accuracy: baseline `6.9356` → candidate **`5.6225` MAE** (**`-1.3131 [-1.6321, -0.9957]`**); baseline `9.7275` → candidate **`8.2018` RMSE** (**`-1.5257 [-2.0138, -1.0242]`**).
  - Matched frozen-EI (`2026-11-15`) outcomes: `-0.1067` RMSE (`[-0.7787, +0.5445]`), `-0.00174` log loss (`[-0.05127, +0.03851]`); oracle realized-minutes diagnostic `-0.8843` RMSE (`-0.7776` vs availability).
- **`#240` (2023–25 exposed historical cohort, `1,496` reg games / `31,952` appearances / `1,494` team-outcome games):**
  - Exact `#239` parity reproduced: `add_opp − recal = -3.0358` regular / `-5.7052` playoffs.
  - Adding naive 10-game rolling projected rotations (`add_opp_proj_rot`) worsened NLL (`+0.1981 [+0.0200, +0.3904]` regular, `+0.8328` playoffs) and downstream frozen-SPM RMSE (`+0.0290 [+0.0061, +0.0514]`) relative to `#239` `add_opp`.
  - Separately labeled realized-minutes diagnostic (`oracle_rot_diagnostic − proj_rot`) achieved **`-1.8099 [-1.9778, -1.6430]`** normalized NLL regular (`-1.6839` playoffs), proving rotation composition has strong signal that requires availability-aware pregame minutes (`#170`) rather than noisy rolling averages.
  - **Decision:** Retain `#239` `add_opp` and game-agnostic `#125` reference; re-test rotation-aware Skills prospectively once `#170` accrues a multi-week 2026–27 cohort.

## Verification

- `uv run pytest tests/test_availability_170_runner.py tests/test_skill_rotation_240.py tests/test_pragmatic_roster.py tests/test_availability_minutes.py -q`: passed
- `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src`: clean
- Independent fresh-context review completed before PR merge.
