# Agent run: xPM luck-adjusted possession targets and game-state controls

- **Date:** 2026-12-07
- **Status:** Awaiting review. The #352 drift falsification is triggered and diagnosed, not fixed (see Decision).
- **Related issues:** #352 (parent #350), spec #351
- **Branch / commit / PR:** `claude/issue-352-xpm-targets`, not pushed, no PR.

## Objective and authorized scope

Implement spec §3.1, §3.2, the control construction of §3.3, and ADR-0056 for xPM: `w_2pa` in {0, 0.25, 0.5} and `raw` targets, strict as-of p̂ with an fg2 class, pre-possession margin, late margin, garbage time, `foul_state`, `foul_state_wide` and `gt_weight`. No edits to `bil.models.{lebron,pipm,bpm,darko,rapm}` or `bil.evaluation`.

## Work completed

- `src/bil/models/xpm/possessions.py`: build, manifest, falsification. Output `data/processed/xpm-possessions-v1/` (private).
- `tests/test_xpm_possessions.py`: 17 tests (arithmetic, as-of padding and no look-ahead, widened ownership, context timing, garbage parity incl. real 2021-22, foul edges).
- `docs/research/xpm-possessions.md` and `xpm-possessions-v1.json`: decisions and aggregate falsification (2004-05 to 2022-23 only).

## Key decisions and discoveries

- `y_w0` equals #314's frozen `adj_shooter_modelrow_asof` to 1e-15 on every development season.
- Drift versus actual points exceeds 0.2 per 100 in 13 of 16 regular seasons at w0 and w25 and 15 of 16 at w50 (mean signed -0.48, -0.65, -0.82). It is inherited from #314's p̂ and dominated by the 3PA term, concentrated early in seasons. Residual variance falls in every season. Open decisions are in the note.

## Verification performed

| Check | Actual result |
| --- | --- |
| Full build, 19 seasons | 4,038,031 rows, 355 s, 0.92 GB peak RSS |
| `uv run pytest -q` | 1292 passed, 16 skipped (after merging origin/main) |
| `uv run ruff check .`, `ruff format --check .`, `uv run mypy src` | Pass |
| Independent review | Done: no blockers, doc fixes applied |

## Blockers and remaining risks

The drift criterion fails, so #352's falsification clause says to diagnose p̂ before #354. No fix was applied because the spec pins the rule.

## Next actions

Maintainer decision on the p̂ drift (accept, or add an Original as-of recentering rule), then independent review, then #353.

## Update: v2 recentering (lead decision)

Added strictly as-of league recentering of p̂ by shot class (500-attempt minimum, clip [0.001, 0.999], Original), amended in spec §3.2 and ADR-0056. Rebuilt as `xpm-possessions-v2` (358 s, 1.06 GB peak RSS). Drift improved (mean signed −0.11, −0.19, −0.26 per 100 at w0, w25, w50) but still exceeds 0.2 in 3, 8 and 11 of 16 seasons; 2021–22 is worst. Variance results unchanged. No constants tuned. Details in `docs/research/xpm-possessions.md`.

## Decision (lead, 2026-12-07)

- The #352 drift criterion (|drift| ≤ 0.2 per 100) is still exceeded in some seasons after the as-of recentering, mainly through the 2PA term and in 2021-22. The falsification is recorded as triggered and diagnosed, not fixed.
- Per the specification's exit gate, no further p̂ rules or constants are added. v2 is accepted.
- The residual drift is not uniform within a season. An independent review found 2021-22 regular-season drift at w25 of Oct +1.40, Nov −0.44, Dec −1.21, Jan −0.20, Feb −1.15, Mar −1.80 and Apr −2.62 per 100 (season mean about −0.9). #353's RAPM therefore includes one unpenalized intercept per season and calendar month (specification §3.3). That absorbs month-level drift. Within-month drift is not absorbed and could load onto players whose minutes cluster in time.
- The `w2-0` arm, which has the lowest drift, is already a preregistered #355 ablation. It tests whether 2PA luck helps despite the drift, and whether the monthly intercept is enough.
