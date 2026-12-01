# Agent run — #170 census compatibility and receipt binding

- **Branch:** `codex/issue-170-census-bridge`
- **Scope:** Audit available pregame input coverage, and fix historical transaction supersession and provenance in the #256 roster recipe.

Checked the SHA-verified #55 capture archive and #256 census receipts against the capture-bound #217 movements. On four exposed capture dates all 43 verified PDFs parsed, and 26 of 33 scheduled games had a timely report on the exact as-of schedule revision. Seven had a census available, and zero had both usable rosters after applying the movement ledger. Both census captures started with 26 complete teams. [Coverage results](../research/availability-minutes-protocol.md#first-census-compatibility-check-2026-12-01)

A later visible, unambiguous clean movement that agrees with the census now supersedes an earlier blocking movement. Census-only agreement continues to resolve its own block. The roster source digests now bind the census receipt and visible transaction sources, including excluded or superseded rows. The change resolves the synthetic case but does not open the real scoring interval. The later capture still has 69 unknown players. The single transaction capture also cannot account for source updates after retrieval.

Focused roster, minutes and audit tests passed (28 tests). Ruff and mypy passed on the modified files. No outcome was opened, no prospective cohort started, and the existing collectors were not modified.
