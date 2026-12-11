# Matchup defense opening-day validation follow-up

The review of #517 found +0.01336 overall start-of-season K0 RMSE for
the playmaking court head and an untested observed-minus-expected 3P
residual. This branch keeps the frozen #221 anchor, existing court
results and original court-tuned K0 results.

A separate opening-day model fits prior K0 residuals and selects the
exposure gate and ridge penalty via earlier-season validation. The
initial replay reused final-origin K0 labels for training. The final
replay rebuilds the training labels with each season's closing penalty
and uses the original evaluation labels only for scoring. The
archive supports two tuned outer folds, 2021–22 and 2022–23. The earlier
two cohorts keep the box forecast. Playmaking still improves both
court slices and its tuned-opening K0 interval spans zero. The true 3P
residual, tested with and without volume, leaves the court intervals
spanning zero. The [audit report](../research/m12-data-remediation.md)
records the exact values and remaining independent-evidence requirement.

Ruff, format, mypy and 14 focused tests passed locally. The scored JSON
is saved at
`data/processed/m12-audit-remediation-evidence/matchup-chronological-k0.json`.
Existing matchup Parquets were verified by hash and reused. Branch
`codex/issue-486-opening-k0` starts from `f8ce167`. The #486 promotion
gate remains open and this branch proposes no default changes.
