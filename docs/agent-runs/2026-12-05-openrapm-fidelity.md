# OpenRAPM fidelity replay

Worktree branch `codex/openrapm-fidelity` covers #377–#380. The original v1 freeze and published evidence remain at the original paths. The v2 freeze follows the Days 1–14 development check and precedes the outer fits.

The production event bridge recovered 13,213 of 13,213 missing Gold 2023–24 stable three-point distances and 14,139 of 14,139 in Gold 2024–25. The same omission affected 12,659 of 79,173 attempts in the 2022–23 development season. All 12,659 were recovered. Every replacement is a unique pinned game/event join with matching shooter, team, shot class and result.

The development job uses `data/processed/openrapm/fidelity-cache` and logs to `data/processed/openrapm/fidelity-run/development-stages.log`. Completed training, warm-up and donor artifacts are reusable within this v2 run. The focused suite passed 25 tests with the optional OpenRAPM dependencies. The independent code review confirmed the chronology and archive recovery. It identified the need to measure later prediction effects separately from the exact post-Day-45 rating check for observed players. The validation computes both checks.

The paired development policy passed the frozen gate. Full OpenRAPM possession MSE fell by 6.216 in 2021–22 and 11.228 in 2022–23 over calendar Days 1–14. From day 45 onward the observed ratings and scoring levels matched exactly in both seasons. The remaining prediction change from carries lowered late MSE by 0.180 and 0.033, respectively. The development receipt and freeze are tracked under `docs/research/`. The outer replay, descriptive agreement, artifact checks, and final CI and review are pending.
