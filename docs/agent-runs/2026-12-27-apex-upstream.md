# December 27 · APEX upstream builders

[Issue #996](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/996) · [PR #999](https://github.com/andrewcukierwar/basketball-intelligence-lab/pull/999) · `feat/apex-upstream-996` from `637d7e9a` · [commands and data boundaries](../research/apex-upstream-daily.md)

## Changes and review

- `9c558a94` ported stages 4.1a, 4.1b and 4.2. The command consumes a trusted JALEN refresh and external historical panels. A separate runner input directory preserves the 19-file baseline. Both coach features are now included in the minutes parquet.
- Independent review identified a March 4, 2026 late injury report that changed normalization for an earlier tip. Stopped the first rehearsal. In `b12561ff`, the candidate remains in the rebuilt skeleton but only prior appearances and available draft cohorts set the scale. Re-review confirmed all 28 earlier inputs stayed identical when the player was removed. Also recovered 16 games in the final weeks of historical weekly updates and selected the shot-quality fallback per game.
- The first full ratings run withheld publication for neutral-site game `0022600189`, which had two null box home flags. `78f46038` checks context before training and accepts missing flags only on neutral courts with designated sides. Independent review confirmed Indiana as home, Denver as away and explicit conflicts still rejected. All five GitHub checks passed at that commit.

## December 27 rehearsal

Ran `python -m bil.models.apex_upstream` with the cached December 26 coach release, then `python scripts/apex_daily_run.py replay` on the derived refresh. Local outputs are under `artifacts/apex-upstream/2026-12-27/refresh-20261227T160806Z` and its sibling with suffix `-replay`. Recomputed all 48 artifact, eight builder and three replay hashes successfully. Forecast parquet SHA-256 was `9cc79033cd54b66b5f55bb77340ef07545254f0f7c1ee34e0ecc72797daffb52`.

- The December 27 refresh passed. The older December 26 refresh failed on the 47.733-minute December 23 box. The new roster covered 24 slate team-games. Another 246 team-games between v4 and the new snapshot required forward carry. The resolver logged 371 unmatched player entries across 407 snapshot revisions. One additional snapshot between rehearsals added two slate candidates.
- Minutes had 566,403 rows, 26,578 team-games and 951 distinct values for each 2027 coach share. All 512 slate candidates had null outcomes. Live PBP covered 454 of 465 completed regular-season games. Enrichment had 3,060,948 rows. The 31-season ratings step took 1,414 seconds and emitted 1,510,815 player and 69,690 team rows. All required joins passed.
- The downstream replay covered 14,593 completed games and all 12 unplayed games. All 12 had finite H2, H4, combined totals, JALEN v1 and ensemble forecasts with null outcomes. Maximum ledger errors were 1.42e-14 for margin and 1.42e-13 for total. This was an unsigned rehearsal.

## Verification and next steps

`ruff check .`, `ruff format --check .`, `mypy src` and `pytest -q tests/test_apex*.py tests/test_market_eval_lineage.py` passed (27 focused tests). At `b12561ff`, the local Python suite passed in parts (5,313 regular checks, eight sandbox-blocked localhost/process tests rerun separately and three archive tests with the pinned snapshots). Offline baseline verification confirmed FreeTSA, 19 modules and 725 games over 15 weeks. All 72 PULSE code hashes matched.

[Follow-up #1000](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1000) covers week-ending snapshots without PBP and the unused 2027 rotation home flags. No live deployment, scheduled job or enrollment. The December 31 enrollment-eve re-pin remains pending.
