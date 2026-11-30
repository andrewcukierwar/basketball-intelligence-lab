# Fixed-W2 context experiment for #223

Completed the registered fit and independently scored the frozen forecasts for ten outer blocks. The reviewed archive runner verified the #36/#39 incumbent anchor receipts from the separate career run, used the fixed Full #30 prior and chronological W2 support, and reproduced all opening coefficients and predictions from scratch. Its receipts and scored diagnostics live in the ignored `data/processed/final_rapm_history/issue-223-context-v1` folder. The report records only aggregate evidence and SHA-256 pins. [Context results](../research/final-rapm-context-results.md)

## Reproduction order

1. On the exact reviewed fit commit, run `final_context_run.fit_context_trial(data, output)`. Use a fresh output directory, the previously pinned incumbent replays and one local worker.
2. On the reviewed scoring commit, run `final_context_score.score_context_possessions(data, output, index_pin, fit_commit, receipt)` against that independently checked index.
3. On the reviewed diagnostic commit, run `final_context_diagnostics.score_context_diagnostics(data, output, index_pin, fit_commit, possession_pin)` in the same private run. It publishes the disjoint K0, then pregame and dated rating stability receipts, carrying the cumulative budget.

## Review and verification

Independent Terra review approved the registered fit, checked the completed index, and reviewed all score-only entry points before their archive execution. The possession review found two defects in slice reporting. The scoring correction uses per-role W2 exposure and determines inference support across both seasons before publishing any slice intervals. The exact correction cleared focused re-review.

Ruff lint and format passed, and mypy checked 111 source files. The integrated pytest suite reported 800 passed, three skipped and two existing NumPy warnings from the skill-bundle test.

The rolling offset passed both registered possession utility gates. The joint fit failed the possession and disjoint player gates. The strict game comparison stayed within the regular-season guardrails. Its separate playoff log-loss interval upper bounds exceeded +0.003. No model change advances to #226.

Next in the queue is the retrospective defensive-tracking shrinkage fit in #249. ADR-0048 explicitly approves the retrospective tier, and the frozen #38 inputs are present locally. The fit still needs its separately reviewed no-outcome forecast freeze. [ADR-0048](../DECISIONS.md#adr-0048--maintainer-decisions-on-direct-capture-next-day-admission-and-mirror-captures)
