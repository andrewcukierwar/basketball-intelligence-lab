# OpenRAPM fidelity replay

Worktree branch `codex/openrapm-fidelity` covers #377–#380. The original v1 freeze and published evidence remain at the original paths. A v2 freeze will follow the Days 1–14 development check and precede the outer fits.

The production event bridge recovered 13,213 of 13,213 missing Gold 2023–24 stable three-point distances and 14,139 of 14,139 in Gold 2024–25. The same omission affected 12,659 of 79,173 attempts in the 2022–23 development season. All 12,659 were recovered. Every replacement is a unique pinned game/event join with matching shooter, team, shot class and result.

The development job uses `data/processed/openrapm/fidelity-cache` and logs to `data/processed/openrapm/fidelity-run/development-stages.log`. Completed training, warm-up and donor artifacts are reusable within this v2 run. The focused suite passed 24 tests with the optional OpenRAPM dependencies. The independent code review confirmed the chronology and archive recovery. It identified the need to measure later prediction effects separately from the exact post-Day-45 rating check for observed players. The validation computes both checks.

Pending verification includes the paired 2021–22 and 2022–23 decision, exact committed v2 freeze, Gold/Silver replay, all descriptive seasons, final artifact checks, and final independent review and CI.
