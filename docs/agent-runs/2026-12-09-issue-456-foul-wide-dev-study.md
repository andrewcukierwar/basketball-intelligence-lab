# Agent run: `foul-wide` development-period study (#456)

- **Date:** 2026-12-09
- **Status:** Awaiting review
- **Related issues:** #456 (follow-up from #428 / PR #453)
- **Branch:** `claude/issue-456-foul-wide-study`. The criterion was committed at `0c1da10`, and the run is at `72790ee`.

## Work completed

- Pre-declared the criterion in `docs/research/xpm-foul-wide-dev.md` and committed it before writing or running any fitting code.
- Added `scripts/xpm_foul_wide_dev.py`. It runs the #26/#353 development blocks (eight origins in 2021–23, rows before 2023-07-01 only), with both arms at `xpm`'s selected h and λ. The output is a date-clustered paired bootstrap (seed 456). Tests cover the decision rule, the interval, and the fact that the arms differ only in the foul column.
- Committed the aggregate `docs/research/xpm-foul-wide-dev.json` and filled in the results. Added a pointer from `xpm-validation-v2.md`.

## Result and decision

- **Result.** `foul-wide` minus `xpm` = **+0.307 [+0.081, +0.509]** points² (per-100 scale), so `foul-wide` is worse. By season: 2021-22 +0.75 (worse), 2022-23 −0.14 (inconclusive).
- **Decision.** The pre-declared rule says keep `foul_state`. No spec amendment and no new freeze.
- **Reproduction check.** The `xpm` arm reproduces the #353 selection's pooled MSE (14,088.8215704, equal to floating-point summation order).
- **Discovery.** The fitted foul coefficient flips sign: `foul_state` is +0.2 to +2.7 and `foul_state_wide` is −3.5 to −2.2. The interpretation is Inferred and untested.

## Verification

| Check | Result |
| --- | --- |
| Leakage | The latest loaded row is 2023-06-12; the script raises an error if any row is dated 2023-07-01 or later |
| `pytest -q`; ruff check/format; mypy src | 1486 passed, 4 skipped; clean |

## Next actions

- Review, PR, merge and close #456. No follow-up is proposed.
