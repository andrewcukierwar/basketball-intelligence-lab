# Agent run: Season PULSE v2 fixes and the `pulse-season-v4` build (#476)

- **Date:** 2026-12-10
- **Status:** Review blocker fixed; awaiting focused re-review
- **Related issues:** #476 (parent #357; spec #475 / PR #477; next #360 and #361)
- **Branch / commit / PR:** `claude/issue-476-pulse-season-v4`. The build is at `be8280d` and the docs at `78270f9`. PR: see the issue.

## Objective and authorized scope

Implement the #475-pinned Season PULSE fixes, build `pulse-season-v4` from a clean commit, and compare it with v3 on pre-2023 diagnostics only. The maintainer instructed on 2026-12-09 that the M11b issues be worked autonomously.

## Work completed

- **`season.py`:**
  - canonical-season target decay;
  - an E_i ≥ 1,000 floor and one recency-weighted budget per player;
  - centered plain fits for the rookie mean;
  - the stack centered before the blend;
  - `o_prior_centered` and `d_prior_centered` in `season_ratings.parquet`;
  - the `falsification_season` diagnostic (R_season(t)), `prior_spread`, the α grid-edge count and the retired-weight share in `parameters.json`;
  - contract `pulse-season-issue-476-v2`.
- **`features.py`:** season centering (`center_columns`, `season_centered`), which the rolling prior (#360) also reuses.
- **`prior.py`:** the ridge α grid now runs to 100,000.
- **Tests:** five new unit tests.
- **Scripts:** a v4-aware `gen_pulse_season_summary.py`, and the new `pulse_season_r_season_compare.py`.
- **Docs:** `pulse-season.md` has a v4 section, and `pulse-season-v2.json` was generated.

## Key decisions and discoveries

- **The binding falsification is R_season(t), the same target for both builds.**
  - Offense improves (stack 1.054 → 1.040, 11 of 12 seasons). Defense is level (0.836 → 0.835).
  - It did not fire.
- **The #359 R⁽ᵗ⁺¹⁾ table moved up** (1.107/0.927 → 1.140/0.972). v4 changed that target, so the two builds are scored against different truths and the table is not comparable. It is kept and disclosed.
- **Prior spread no longer collapses.** 2014 offense: 0.66 → 0.78. Defense in 2021–25: 0.36–0.38 → 0.45.
- **Ridge + LightGBM still beats the four-model stack** on both sides, as in v3. The `prior-ridge-lgbm` ablation stays.

## Verification performed

| Check | Actual result |
| --- | --- |
| `pytest tests/test_pulse_season.py` | 22 passed |
| ruff check, format; strict mypy src | Pass (local) |
| Build from clean commit `be8280d` | 1,122 s, 3.39 GB peak RSS |
| Determinism: parent 2022 refit vs `priors.parquet` | Bit-identical (max \|Δ\| 0) |
| Identity o = o_prior_centered + o_update | Max error 4.4e-16 |
| M11 `canonical_parquet` and `checked_snapshot`, 6 IDs × 4 dates | Pass |
| REML convergence | All windows, all arms |
| Full rebuild at `635873d` | Byte-identical outputs and parameters |
| Independent review (Opus, fresh context) | One blocker: no unit test for the identity. Fixed with `decompose` plus a test. Non-blocking doc inaccuracies were corrected: the α edge, the defense-spread range, the identity tolerance, the R⁽ᵗ⁺¹⁾ same-truth numbers, the 0-minute O/D gap and the retired-share note. The comparison script now takes arguments. |

## Blockers and remaining risks

- The ridge missingness indicator still covers zones only (unchanged from v3).
- The build ran concurrently with the #360 gate, so its runtime is not a clean benchmark.

## Next actions

- Review, then merge.
- #360 uses these parents, which its loader refits deterministically, for the rolling prior and the θ MLE.
- #361 freezes `pulse-season-v4`.
