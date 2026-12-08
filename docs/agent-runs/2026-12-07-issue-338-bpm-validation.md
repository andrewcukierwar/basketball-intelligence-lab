# Agent run: BPM 2.0 validation report (#338, stage 2)

- **Date:** 2026-12-07
- **Status:** Completed (merged as PR #411; corrections tracked in #414)
- **Related issues:** #338 (parent #335), #336, #337, #339 (pending)
- **Branch / commit / PR:** `claude/issue-338-bpm-validation`, from `origin/main` at `ac28c26` (freeze, #409). Not pushed, no PR.

## Objective and authorized scope

Write the report for the frozen #338 scoring that the lead already ran at `ac28c26`: a results summarizer, a small test, `docs/research/bpm-validation.md`, `docs/research/bpm-validation-v1.json` and this handoff. No scoring was rerun, and nothing in the frozen import closure (`validation.py`, `rating.py`, `spec.py`) was edited. `validation.py` does not import `report.py`.

## Work completed

- `src/bil/models/bpm/report.py`: reads `native.json`, `benchmark.json`, `manifest.json` and the drift record in `bpm-rating-v3.json`; checks the freeze hash; writes aggregates only.
- `tests/test_bpm_report.py`: synthetic inputs; checks filtering, rounding, drift passthrough and freeze-hash rejection.
- `docs/research/bpm-validation-v1.json` (built from the private run) and `docs/research/bpm-validation.md`.

## Key results (all Experimental)

- Primary, native, Gold: `bpm2` is worse than LEBRON v2 on possession MSE (+3.80 [+0.71, +6.75]), inconclusive in days 0–14 (−2.01 [−15.22, +11.18]), worse after day 14 (+4.36). Silver: +8.43 [+3.91, +13.28].
- Structural: `bpm2` − `pipm_classic` is inconclusive overall, better in days 0–14 (Gold −66.26), worse after day 14 (Gold +3.82, Silver +5.88).
- Falsification: `bpm2` does not beat both `hca` and `team_daily` on shared possession MSE (Gold: worse than `team_daily`, inconclusive against `hca`; Silver: inconclusive against `team_daily`, better than `hca`). The team adjustment does not hurt (`T-off` +144.58 worse), with a scale caveat. Raw-BPM drift of 2.37 per 100 is reported.
- Negative ablations: `lead-off` and `T-pad` beat `bpm2` slightly in Gold; `pos3` is inconclusive.
- Shared game metrics are better than possessions for `bpm2` (best Gold margin RMSE and log loss).
- Next-season RAPM: `bpm2` is below every non-BPM comparator.

## Key decisions and discoveries

- Native DARKO and EI have context heads, so only descriptive MSE gaps are given (computed from the JSON means).
- The harness pairs shared-view models only with `team_daily`, `darko_dpm`, `ei_daily` and `hca`. Missing items are listed in the gaps report rather than invented.
- The `T-off` interpretation (level and scale effect) is labeled Inferred and untested.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | Pass: 1275 passed, 16 skipped |
| `uv run ruff check .` | Pass |
| `uv run ruff format --check .` | Pass |
| `uv run mypy src` | Pass (192 files) |
| Independent review | Done by the coordinator's reviewer (numbers and wording); fixes applied in a second commit |

## Blockers and remaining risks

- No independent review has been done; it is required before merge.
- An independent review checked the numbers against the raw run; ten rounding or transcription errors in the markdown were corrected from the JSON, and the possession-versus-game split was attributed (Inferred) to BPM over-dispersion. A report.py helper to generate the markdown was not built.
- The pre-2023 folds were not scored here.

## Next actions

- Independent review of the report against `bpm-validation-v1.json`.
- #339 post-freeze agreement diagnostic (manual table only).
- Push and open a PR only with authorization.
