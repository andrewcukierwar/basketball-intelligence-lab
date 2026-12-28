# M15 historical recovery and coverage · #1001–1004

Branch `feat/m15-historical-gaps` from `8a928211`. Historical sources through 2025–26 only. No training, forecast testing, paid feeds, deployments or freeze changes. Keep all issues open.

## #1003 · Partial recovery

The raw request for season_end 2022 names 2021–22. The strict parser stopped at the first negative minute. There are 11 across four games, plus one game with 172 team minutes. The 2022–23 log succeeded. No corrected official capture in the store. [Build instructions](../research/transactions-prenba-priors-674.md#partial-g-league-recovery-1003).

| NBA G League ID | ESPN event | Matching NBA IDs / ESPN rows |
|---|---|---|
| 2022100402 | 401369014 | 12/18 |
| 2022100417 | 401369029 | 12/19 |
| 2022100457 | 401369069 | 9/22 |
| 2022100498 | 401369110 | 9/19 |
| 2022100503 | 401369115 | 6/18 |

Same-date ESPN candidates have 479–480 combined minutes but incomplete player ID links. Quarantined all 96 rows without mixing sources. Recovered 8,555 rows across 453 games and 493 players, team minutes 238–280. No duplicate player-games. V3 contains all 102,791 prior rows and 111,346 total. NCAA digest unchanged. The two v3 builds produced identical coverage JSON including file hashes.

Among 1,128 first canonical appearances from 2015–16 to 2025–26, prior dated G League coverage rose from 365 to 369 (32.7%). NCAA covers 748 and EuroLeague 78. These are event-date counts, not evidence of pre-tip publication. The [existing international inventory](../research/rookie-lines-939.md) limits NBL to private use and identifies no licensed Spanish or French copy. Adriatic access remains unverified. ABA optional under #945. Spring ledger v3 marks zero protected among 150 team-draft rows in 2005–09, so treat historical protection coverage as uncertain. Historical pt_defend and drives span 2014–26 ending years, Synergy and PtShot 2016–26. APEX annual inputs shift one season forward. No current-season enrichment or use of v3 in frozen forecasts.

## Schedule, availability and markets

- #1001. All 11 null-team and six missing mirror games have correct designated sides in v4 against the alternate schedule and both teams played. This checks input recovery only. Minutes fallback and T−30 replay remain open.
- #1002. The local unified submission table covers 2018–19 onward via SportsDataverse and 2021–22 onward via official PDFs. Across 2013–14 to 2025–26, 432 team-games lack inactive-list rows, including 130 before 2018–19. All 3,016 unverified absences remain unknown. Without independent capture receipts, missing versus confirmed empty remains unresolved. Never infer pre-tip starters from final boxes.
- #1004. Games include play-ins, playoffs and Cup finals. Counts below are paired open/close games. Every spread and total has a close. Missing moneyline closes are 16 in 2022–23 and one in 2023–24. Lowest closing coverage is 1,304/1,320 (98.79%). No spread or total opens for the 656 games after Jan 16, 2023 that season or any of 2023–24. Historical feeds include consensus sources, so source splits are not individual bookmaker timestamps. Keep gaps missing.

| Season | Games | Spread | Total | Moneyline |
|---|---:|---:|---:|---:|
| 2021–22 | 1323 | 1319 | 1319 | 0 |
| 2022–23 | 1320 | 661 | 660 | 0 |
| 2023–24 | 1319 | 0 | 0 | 0 |
| 2024–25 | 1321 | 1311 | 1314 | 1311 |
| 2025–26 | 1322 | 1322 | 1322 | 1322 |

## Verification

```sh
.venv/bin/python -m pytest -q tests/test_pre_nba_priors.py tests/test_market_eval_lineage.py -k 'not test_gleague_as_of and not specs_and_url'
.venv/bin/ruff check src/bil/data/pre_nba_priors.py tests/test_pre_nba_priors.py
.venv/bin/mypy src/bil/data/pre_nba_priors.py
.venv/bin/python - <<'PY'
import duckdb
db = duckdb.connect()
for stmt in db.extract_statements(open('scripts/m15_historical_audit.sql').read()):
    result = db.execute(stmt)
    if result.description[0][0] != 'Count':
        print(*result.fetchall(), sep='\n')
PY
```

12 passed, two date-boundary tests deselected. Ruff and mypy passed. DuckDB assertions passed for schedule, unknown absences and recovery. Opus 5.6 independently approved code, tests and SQL on static review and re-review. No full suite or PR because PR CI automatically selects season-specific tests including the excluded season. Next steps are independent confirmation of the five game boxes, verifying missing historical evidence where available and separate approval before changing frozen inputs.
