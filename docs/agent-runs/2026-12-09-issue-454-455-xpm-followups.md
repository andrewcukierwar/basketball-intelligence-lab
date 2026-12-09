# Agent run: xPM veteran age imputation and ADR hash normalization (#454, #455)

- **Date:** 2026-12-09
- **Status:** Awaiting review
- **Related issues:** #454 and #455, follow-ups from #425 and #428. #456 (`foul-wide` study) was filed and has not been started.
- **Branch:** `claude/issue-454-455-xpm-followups`

## Work completed

- **#454.**
  - `AttributeTable.demographics`: a veteran with an unknown birth date gets the rookie mean age plus its seasons since debut, with consistent age terms.
  - Added a new test, which fails on the old code. Updated the #425 test that had encoded the old behaviour.
  - Built the private `xpm-prior-v5` at `2e207d2` and compared it with v4 in `xpm-features.md`.
- **#455.**
  - `adr_text` now returns the section with trailing whitespace trimmed to a single newline, and accepts injected text for testing.
  - Added a new test.
  - Added a note to `xpm-validation-v2.md`.

## Key decisions

- **One year per season.** Pre-2023 data shows about 0.95 years of age per season of experience. Using one year per season keeps the rule closed-form, so no new stored parameters are needed.
- **No new freeze.** Both modules are hashed only by `xpm-freeze-v1` and `xpm-freeze-v2`. Before this change, v2's code hashes still matched `main`; it was historical only because of the ADR-0061 text. This change also breaks v2's code hashes, which the issues anticipated: a new freeze version is needed. v5 feeds a future freeze version only.

## Verification

| Check | Result |
| --- | --- |
| `pytest -q`, ruff check/format, mypy strict | 1482 passed, 4 skipped; clean |
| prior-v5 vs v4 | 344 veteran rows moved (mean Δ 0.172 per 100 over those rows), other rows ≤ 0.002. α unchanged. The falsification total moves from 0.00539 to 0.00526. |
| v2 freeze ADR hashes under the new rule | ADR-0061 matches the frozen value; ADR-0056 does not; the code hashes differ. The freeze stays historical. |

## Next actions

- Review, PR, merge and close #454 and #455. #456 remains open for triage.
