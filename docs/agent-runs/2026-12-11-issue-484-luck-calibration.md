# Split possession luck follow-up

Issue #484 asks whether fuller possession coverage fixes denominator and
shooting-selection distortion without degrading the frozen RAPM comparison.
The follow-up preserves the original ledger and every previous RAPM
score. It adds a direct segment versus pooled comparison with paired
game intervals and a separate prior-only luck replay on the same held-out
games. The #490 regular-only diagnostic still runs.

The full-pool swing moves from −0.161 to +0.096 points per 100 when
rates are estimated on the earlier admitted pool. The stable-minus-full
gap persists at −0.781. Padded rates and the playoff slice show calibration
variation. The segment-only comparison remains inconclusive and the
original stable/playoff advancement criteria remain unmet. See the
[research report](../research/m12-data-remediation.md).

Ruff, format, mypy, 11 focused tests, both pinned replays, and the continuous
regular-only diagnostic passed locally. The two new JSON receipts are
stored under `data/processed/m12-audit-remediation-evidence`. The scoped
branch `codex/issue-484-luck-calibration` starts at `ba62a59`. The
issue remains open for the registered advancement and selection evidence.
