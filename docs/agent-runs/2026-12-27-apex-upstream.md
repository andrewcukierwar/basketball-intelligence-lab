# December 27 · APEX upstream builders

[Issue #996](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/996) · `feat/apex-upstream-996` from `637d7e9a` · [commands and data boundaries](../research/apex-upstream-daily.md)

Ported stages 4.1a, 4.1b and 4.2. The new daily command consumes a trusted local JALEN refresh and external historical panels. A separate runner input directory preserves the 19-file freeze. The original phase 4 parquet omitted the two coach columns. Both now ship with the minutes.

The December 27 refresh at 16:08 UTC passed the input gates. The earlier December 26 refresh failed on incomplete boxes, including the 47.733-minute December 23 game. The December 26 roster covers 24 slate team-games, including interim appointments where applicable. The 246 team-games between the v4 cutoff and the new snapshot still require causal carry. The report resolver logged 370 unmatched player entries across 406 snapshot revisions.

The rebuild emitted 566,401 minutes rows, 26,578 team-games and 951 distinct values apiece for the 2027 coach shares. All 510 slate candidates had null results. Live PBP covered 454 of 465 completed regular-season games. Enrichment had 3,060,947 rows and no missing minutes joins.

`ruff check .`, `ruff format --check .`, `mypy src` and `pytest -q tests/test_apex*.py tests/test_market_eval_lineage.py` passed (24 tests). Offline baseline verification confirmed FreeTSA, 19 modules and 725 games over 15 weeks. All 72 PULSE code hashes matched. Complete the real ratings replay, downstream rehearsal, independent review and CI before integration. No live deployment or enrollment. The December 31 re-pin remains pending.
