# December 27 · APEX upstream builders

[Issue #996](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/996) · `feat/apex-upstream-996` from `637d7e9a` · [commands and data boundaries](../research/apex-upstream-daily.md)

Ported stages 4.1a, 4.1b and 4.2. The new daily command consumes a trusted local JALEN refresh and external historical panels. A separate runner input directory preserves the 19-file freeze. The original phase 4 parquet omitted the two coach columns. Both now ship with the minutes.

The December 27 refresh at 16:08 UTC passed the input gates. The earlier December 26 refresh failed on incomplete boxes, including the 47.733-minute December 23 game. The December 26 roster covers 24 slate team-games, including interim appointments where applicable. The 246 team-games between the v4 cutoff and the new snapshot still require causal carry. The report resolver logged 371 unmatched player entries across 407 snapshot revisions.

The rebuild emitted 566,403 minutes rows, 26,578 team-games and 951 distinct values apiece for the 2027 coach shares. All 512 slate candidates had null results. Live PBP covered 454 of 465 completed regular-season games. Enrichment had 3,060,948 rows and no missing minutes joins.

`ruff check .`, `ruff format --check .`, `mypy src` and `pytest -q tests/test_apex*.py tests/test_market_eval_lineage.py` passed (27 tests). Offline baseline verification confirmed FreeTSA, 19 modules and 725 games over 15 weeks. All 72 PULSE code hashes matched. Complete the real ratings replay, downstream rehearsal, independent review and CI before integration. No live deployment or enrollment. The December 31 re-pin remains pending.


Independent review of `9c558a94` found a March 4, 2026 late injury report affected the normalization for an earlier tip. Stopped the initial rehearsal and restarted through the CLI. The candidate remains in the rebuilt skeleton but is excluded from the pre-day scaling population. Normalization now uses prior appearances and available draft cohorts only. Also recovered 16 games in the final weeks of historical weekly updates and made the shot-quality fallback per game. The second run saw one extra injury snapshot and two extra slate candidates. Independent re-review approved `b12561ff`. The original 19 files remain untouched.

Full local `pytest -q --tb=short` on the initial implementation yielded 5,311 passed and 3 skipped plus eight sandbox permission failures. Those eight passed separately with localhost and process access. The environment lacks pytest-xdist so the suite ran serially. Remaining limitation inherited from stage 4.2, a week ending on a snapshot without PBP can postpone an accumulated four-factor update, observed on June 7, 2019. The new rating clock tests cover the earlier week truncation and report timing.


The first complete ratings run produced 1,510,815 player and 69,690 team rows. Publication refused game `0022600189` (neutral site, both box home flags null). Moved the context check ahead of training and accepted missing flags only for neutral venues with a designated side. Explicit conflicts still fail. The refreshed data passed preflight. On `b12561ff`, the full Python suite passed in parts (5,313 regular checks, 8 localhost/process checks and 3 checks with the archived snapshot environment variables configured).
