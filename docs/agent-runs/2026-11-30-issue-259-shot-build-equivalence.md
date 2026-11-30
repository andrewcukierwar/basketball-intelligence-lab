# Agent run: V3 shot build equivalence (#259)

- **Date:** 2026-11-30
- **Status:** Result ready for the maintainer's ruling. Independent review not yet done.
- **Related:** #259, #254, ADR-0048
- **Branch:** `claude/issue-259-shot-build-equivalence`, local commits only, not pushed, no PR.

## Objective

Measure whether replacing pinned `shotdetail` with V3-derived shots changes any pilot build output on exposed games. Adopt or register nothing.

## Work done

- `scripts/v3_shot_build_equivalence.py`: patches the single shot read (`bil.data.pilot.shot_rows`) and fixes the clock, then runs the unmodified `build_pilot` and `rapm_rows.build_rows` in modes `frozen`, `baseline` and `v3`, and compares all output files byte for byte (logical diffs on mismatch). Optional positive control drops one team's shots.
- `tests/test_v3_shot_build_equivalence.py`: 9 synthetic tests (reader shape, seam patch and restore, season parsing, cohort selection, chart and file comparison).
- `docs/research/v3-shot-mapping.md` §6: seam, scope, results, limits.

## Result

151 games built three ways: all 31 games holding a disagreeing or unmatched shot (13 in 2023–24, 5 in 2024–25, 13 in 2025–26) plus 40 seeded controls per season. In every season `frozen` equals `baseline` and `baseline` equals `v3` in all 16 files (pilot tables, RAPM rows and both manifests). No difference to report. Positive control: 15 of 16 files differ when a team's shots are dropped.

## Decisions and caveats

- Scope is the cohort, not full seasons (the other games have identical shot input). Full-season builds were not run.
- 2023–24 and 2024–25 used event source `v2`; 2025–26 used conditional `v3r4`.
- Clock fixed in both pilot and row builds so timestamps do not mask differences.
- Counts file `data/interim/v3-shot-build-equivalence-2026-11-30/counts.json` (private, sha256 `363fe213960d4b158deb715c14a455848ea793d7bb88704595efac3dbbe43e5f`, code commit `4387d530c28a983a7d04b3c8b8b23de243419be2`). Byte stability across reruns not tested. Build outputs sit under `builds/` in the same directory (7.5 MB), not committed.

## Verification

See the final report for the pytest, ruff and mypy runs.

## Next actions

Maintainer ruling on the six both-located rows. If adopted, a registered non-frozen entry point still needs the §3 threshold.
