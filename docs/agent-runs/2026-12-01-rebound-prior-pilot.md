# Lagged rebound prior pilot

**Scope.** #288, base `c7685ba`. Frozen exposed-target diagnostic after #257's source audit. No current-season inputs or 2025–26 outcomes.

- Prespecified one nested defensive ridge comparison. Independent pre-fit review flagged a fold-freeze ordering problem; the executed workflow froze each fold separately before roll-forward or scoring.
- The 934-player-season pooled all-key RMSE delta was −0.00102 with a paired player interval of [−0.00439, +0.00224]. Matched support also failed the positive-evidence gate. The 148 unsupported keys retained exact box predictions.
- Predictions, fit receipts and score JSON replayed byte for byte. An independent DuckDB join and separate row-level player bootstrap verified all point estimates and intervals. The private protocol, scripts and run outputs are under `data/processed/rebound-prior-pilot-288`.
- Retain frozen box defense and archive the negative advancement decision. No possession test was run after the target screen failed. [Results](../research/lagged-rebound-prior-pilot.md)
