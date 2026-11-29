# #223 final RAPM context design checkpoint

- 2026-11-29 ET
- Independently reviewed outer design. The study runner, fit and score are pending.
- `codex/issue-223-final-rapm-context` based on merged #215 at `a49a2bf6756222ead827aaa1b2a12c25d2ef836c`. The matched W2 design was checked against reviewed #215 revision `e9dbb20` and verified against the merged protocol and input audit hashes.

The [protocol](../research/final-rapm-context-protocol.md) defines a no-context control, the incumbent rolling offset, a single pre-outer frozen offset and joint fitting. It holds prior, penalties, W2 dates and scored keys fixed. It keeps run-outs in the canonical pool, defines separate training-only sensitivities for run-outs and garbage time, and requires the claimed gain to persist on action possessions outside garbage time. The practical gates and support floors are study-design choices set ahead of fitting.

For the venue audit, verified the four `SEASON_PINS` row manifests and pilot input digests using `verify_row_set` and `verify_pilot`. Grouped the pinned model keys and game metadata by season type and venue flag after joining `(game_id, game_revision)` to `(game_id, revision)`. Counted the `v2_home_designation` tag from accepted game reconciliation rows separately. Every flag was null. The five lower-trust 2024–25 games remain an orientation sensitivity and there is no verified neutral-site denominator.

Ran `pytest -q -p no:cacheprovider tests/test_rapm_context.py tests/test_rapm_multiseason.py tests/test_rapm_targets.py` with `PYTHONPATH=src`. All 69 synthetic and contract tests passed. Historical fitting and scoring remain pending. The checkpoint read no EPM values or 2025–26 data.

A fresh reviewer independently reproduced the venue and source-stream checks, verified the merged #215 pins and reran all 69 focused tests. Implement and pin the fit-only runner and the full-key timing and lineage checks. The legacy clock audit is insufficient for the exact game-revision and full possession-key gate. Then independently review a separate scorer before evaluating the frozen predictions. The score and any later history/context interaction remain separate from #220.
