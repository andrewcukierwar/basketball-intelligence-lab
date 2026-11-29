# #218 Expected Impact identifiability checkpoint

- 2026-11-29 ET
- Independent review verified the audit, proposed registration and 37 focused tests. Historical fit and score pending.
- `codex/issue-218-impact-identifiability` based on `7bd3cc19ab887abcee5c1a0eaa7b6c9700982186`.

Audited the released W2 estimator, SPM prior, signed possession scorer and versioned pregame rating exports. The [proposed registration](../research/impact-identifiability-protocol.md) records the frozen conventions and two separate interventions for testing. No production estimator changed. The numerical effect gates and minimum cold cohort are study-design choices made ahead of outcome access.

Verified prediction-equivalent league, box-minute and role-exposure centering with the real EI refit and export code and generated data. Uniform role shifts require both the compensating possession intercept and shifted cold prior. The team differential is invariant across two full projected rotations. A stale cold value or an empty team can break this property. Joint scaling of observation weights and penalties preserves the sparse RAPM coefficients. Changing only weights changes the fit.

The #129 same-day box history gives every positive projected minute a rostered rating. The synthetic test reproduces the appearance of cold minutes against a stale block snapshot and their disappearance after daily refresh. The cold proxy can be tested on realized-lineup possessions and opening player surrogates. The frozen daily team path supplies an equality control. A pregame test with positive cold minutes requires a separately registered minutes source. [#129 published coverage](../research/refresh-cadence.md#coverage-and-runtime)

| Verification | Result |
| --- | --- |
| Focused `pytest` for `test_expected_impact.py` and `test_rapm_prior.py` | 37 passed |
| Full `pytest -q -rs -p no:cacheprovider` | 629 passed, 3 private-fixture skips, 2 NumPy warnings in the existing Skills test |
| Ruff check and format, mypy and `git diff --check` | Passed |

Next, freeze the protocol with independently reviewed executable fit and score checkpoints. The fit phase needs outcome-free forecast receipts and baseline parity. The separate scorer must verify all receipts and publish paired possession, K0-style player and team results with coverage and uncertainty. Historical outcomes and external EPM values were not opened in this checkpoint. Treat 2023–25 as exposed development evidence.
