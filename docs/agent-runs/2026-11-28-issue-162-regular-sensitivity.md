# Agent run: #162 regular-season-only sensitivity registration

- **Date:** 2026-11-28
- **Status:** Awaiting review
- **Related issues:** #162 (ADR-0045), #161, #168, #169
- **Branch / commit / PR:** `claude/issue-162-regular-sensitivity`

## Objective and authorized scope

ADR-0045 approves a separately registered experimental cohort. It adds the fully reconciled regular-season games of 2002–03, 2003–04, 2011–12 and 2013–14 and excludes their playoffs. The regular-season requirements stay unchanged. Missingness and exposure are assessed, comparison is against matched frozen references, and 2002–03 is restricted to the longer RAPM history. Canonical eligibility does not change.

## Work completed

- **Row sets.** Built `issue-162-rows-v1` for the four seasons. The variant is canonical, built from a clean `origin/main` worktree at `6f63d0f` into new private directories.
- **`src/bil/models/rapm/regular_inputs.py`.**
  - `register` writes the registration with pins, coverage, hard checks, the #138 exclusion digest, the timing audit and regular-season missingness and exposure.
  - `verify` is the input-only loader. It reuses the #161 season verification, then keeps regular-season rows and checks counts.
  - The #161 files and the #168 runner are untouched.
- **Registration files.** `docs/research/regular-season-sensitivity-v1.json` is pinned in the module. `docs/research/regular-season-sensitivity.md` holds the cohort, diagnostics and contrast design S1–S3 and N1.
- **Tests.** `tests/test_regular_inputs.py`.

## Key decisions and discoveries

- **Requirements.** All four seasons meet the unchanged regular-season requirements: 98.4–99.0% of games accepted, unresolved possessions at most 0.037%, and 26/26 hard checks.
- **Row counts.** The additions are 542,793 regular rows (`regular_18`), plus 188,234 more with 2002–03 (`regular_19_history`). That brings the stable-lineup cohort to 3.70M and 3.89M eligible rows.
- **Kernel support.** Under the K365 730-day cap:
  - 2013–14 supports the registered 2014–15 origin (S1).
  - 2003–04 needs a new 2004–05 origin (S2).
  - 2011–12 affects outcomes only in the gap-fill contrast S3, which mixes recency with breadth.
  - 2002–03 can only stabilize the 2003–04 label, so it gets a reliability diagnostic and no outcome contrast.
- **Execution deferred.** The #168 protocol excludes #162 partial seasons from its registration, and Codex owns the #168 runner. So execution waits for a versioned runner after #168 lands.

## Verification performed

| Check | Actual result |
| --- | --- |
| `regular_inputs register` | Pass. All builds pass 26 checks, with 0 modeled conflicts |
| `regular_inputs verify --cohort regular_18` / `regular_19_history` | Pass: 3,704,862 / 3,893,096 rows |
| `pytest`, `ruff check`, `ruff format --check`, `mypy src` | See PR |
| Independent review | Pending |

## Blockers and remaining risks

- **No-liveData stratum.** All four seasons are in the no-liveData and no-data.nba stratum, so they are T2 at best under ADR-0044.
- **S3 confound.** S3 confounds recency with breadth.
- **Playoff recovery.** Optional, and it does not block this.

## Next actions

After the #168 runner is frozen, version it to accept `regular_inputs` arms and origins 2004–05 and 2013–14. Freeze it and run S1, S2, S3, N1 and the 2002–03 diagnostic.
