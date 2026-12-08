# Agent run: BPM 2.0 freeze record and validation runner (#338, stage 1)

- **Date:** 2026-12-07
- **Status:** Completed (freeze merged as PR #409; scoring followed in PR #411)
- **Related issues:** #338 (parent #335), #336 spec, #337 build
- **Branch / commit / PR:** `claude/issue-338-bpm-freeze`, merged as PR #409. Nothing dated 2023-07-01 or later was scored, loaded or inspected.

## Objective and authorized scope

Freeze the preregistered spec §7 evaluation before any 2023+ outcome is scored, mirroring PIPM's #401. Stage 2 (scoring and `docs/research/bpm-validation.md`) is not part of this run.

## Work completed

- `src/bil/models/bpm/validation.py`, with commands `freeze`, `score`, `shared` and `dry`.
  - `score` and `shared` refuse to run unless `docs/research/bpm-freeze-v1.json` is committed and equal to a recomputed record (code hashes, build and cache hashes).
  - Native predictor is level + sum OBPM - sum DBPM per 100, level from M11's lag-1 `lebron` head, unrated players get (-1.7, -0.3).
  - Arms: `bpm2` and 8 ablation arms, each exported as an M11 canonical snapshot. `pipm_classic` is exported through `bil.models.pipm.validation.snapshots` (imported, not copied) for the structural pair.
- `tests/test_bpm_validation.py` (synthetic data only): snapshot selection and leakage, predictor arithmetic, the spec §7 pairs, pairing and bootstrap determinism, the freeze check against a temporary git repo, and the committed record's code hashes.
- `docs/research/bpm-freeze-v1.json`, built against `data/processed/bpm-rating-v3` (manifest SHA-256 `3048d462...0036`).

## Key decisions and discoveries

- BPM as-of files already contain carry rows (zero-minute players with a prior rating), so unlike PIPM there is no separate carry table. The snapshot for a date is the as-of rows at the latest cutoff on or before it. A date before the first cutoff raises instead of falling back.
- Opening day for days 0-14 is the first as-of cutoff of the season in the BPM build.
- Ablations are named `team_off`, `team_raw`, `lead_off`, `team_pad`, `position_role_fixed_3`, `pts_season`, `pts_off`, `carry_none`, each against `bpm2`, plus `structural_vs_pipm_classic` (`bpm2` against `pipm_classic`). Head-to-heads against `lebron` and same-day `lebron_native` are secondary additions with the same decision rule.
- Stability arms are `bpm2` and `t_off` (descriptive clock against the final as-of cutoff, at least 500 MP in both seasons).
- Spec §3.8 carry amendment is recorded in the freeze record: amended before the freeze, after v1 rating output, with no outcome scored.
- The same-day `lebron_native` head has no development snapshots, so the dry run skips it. At scoring it loads for 2023-25 as in PIPM.
- Do not edit the hashed files after the freeze. Stage 2 report code belongs in a new module (for example `bpm/report.py`), which is not hashed.

## Verification performed

| Check | Actual result |
| --- | --- |
| Dry run, 2021-22 only, all 10 arms exported, native view scored | Executed in about 4 s; no values reported here |
| `uv run pytest -q` | See final report |
| `uv run ruff check .`, `ruff format --check .`, `uv run mypy src` | See final report |

No independent review has run yet.

## Blockers and remaining risks

- `shared` (M11 scorer) was not run; it needs the committed freeze and touches 2023+ data.
- The M11 shared views use canonical exports with a zero cold prior (recorded as a known deviation).

## Next actions

Independent review of the freeze, merge to main, then stage 2: `score`, `shared`, `docs/research/bpm-validation.md` and the gaps report.

## Review round 1 fixes

- The record now hashes the full `bil.*` import closure of `bpm.validation` and `evaluation.m11_run` (computed with `ast`, 53 modules), and `check_freeze` recomputes it.
- `score` and `dry` assert the BPM build's opening days equal PIPM's `opening_days` for 2021-2025.
- Recorded: the `carry_none` cold values, build commit 4d73f2f (branch only) and its squash d5e90dd, and the corrected `native_verdicts` wording.
- `freeze` refuses to overwrite a committed record without `--force`.
- Tests: an unmocked `check_freeze` against a synthetic build, closure and opening-day tests, and a non-circular leakage test.
