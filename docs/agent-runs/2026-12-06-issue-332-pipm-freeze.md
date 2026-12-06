# Handoff: PIPM #332 freeze record and validation runner

- **Issue:** #332. **Branch:** `claude/issue-332-pipm-freeze`. Nothing from 2023 on has been scored.
- **Freeze:** `docs/research/pipm-freeze-v1.json`. It pins:
  - code hashes for the PIPM modules and the M11 harness files used
  - the `pipm-rating-v2` and `pipm-onoff-v1` manifest digests
  - the M11 cache receipts and the context freeze
  - the 13 arms, the predictor, the cold prior, the cohorts, the ablation pairs and the decision rule
- **Runner:** `bil.models.pipm.validation`.
  - `freeze` writes the record.
  - `score` refuses to run unless the record is committed and unchanged. It then exports M11 canonical daily snapshots per arm and scores the native possession predictor (level + ΣO − ΣD). The level comes from the M11 cache's lag-1 `lebron` head (LEBRON v2 `classic_A`, `recent:30`). Scores are reported overall, for days 0–14 and after, and by season.
  - `shared` runs `bil.evaluation.m11_run.run` on the exports, for the shared-context views and game metrics.

## Decisions
- **Snapshot for a date:** the as-of rows at the latest cutoff on or before the date, plus the arm's carry for every other player (**Original**).
  - Opening day is carry only.
  - A date with no canonical games, such as 2024-12-09, reuses the previous cutoff. That cutoff is stale by at most one game day and does not leak.
  - Players with neither get the native cold prior (−1.7, −0.3).
  - `classic_nocarry` gives every player in `classic`'s carry universe the replacement level until he has an as-of rating, so opening days have a snapshot.
- **Review round 1 (Opus) fixes:**
  - the nocarry opening-day crash
  - no native verdicts against DARKO or EI, whose native heads include context
  - the structural head-to-head is now against M11's lag-1 `lebron`, with same-day `lebron_native` secondary
  - the primary result is named: native view, `outer_gold_2023_25`, all possessions; days 0–14 is the preregistered early result
  - the build outputs are verified against the manifest
  - the bootstrap code, resamples and seed are pinned
  - `shared` checks the freeze and the export digests
  - the cold-prior deviation in the shared game views is recorded
  - `lebron-2026` is recorded as unavailable
  - the secondary stability definition is frozen
- **Level source:** M11's lag-1 `lebron` head (LEBRON v2 `classic_A`, `recent:30`). The primary structural pair against `lebron` therefore differs only in ratings. Same-day `lebron_native` is a secondary comparator.

## Verification
- `tests/test_pipm_validation.py`: 6 tests covering nocarry, a date with no snapshot, the carry union, the stale date, opening day, the cold prior, levels and the M11 canonical loader.
- Smoke export on real data: 816 dates, no duplicate keys, and M11's `canonical_parquet` accepts it.

## Next
After merge, run `score` and then `shared` on main, and write `docs/research/pipm-validation.md`.
