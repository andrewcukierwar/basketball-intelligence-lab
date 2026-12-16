# Historical market odds benchmark, eval-only (#671)

[#671](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/671) asks for opening and closing NBA spreads, totals and moneylines for 2014–15 to 2025–26. They support evaluation only: comparing BIL forecasts with the market and breaking down `BIL − closing line` residuals. This record covers the sources and their rights, the ingest contract, the build's coverage and quality checks, and the gaps that remain.

Evidence labels follow the [project plan](../PROJECT_PLAN.md) §2. The policy is ADR-0084 in [DECISIONS.md](../DECISIONS.md).

## Status

- **Built (2026-12-16).** `bil.data.market_eval_history` pins 17 source files into the private store `data/raw/external/market-eval/historical-671/` and builds `data/processed/market-eval-671/<build>/`. The build used in this record is listed in the [handoff](../agent-runs/2026-12-16-issue-671.md).
- **Acceptance:**
  - Closing spread, total and moneyline coverage is at least 98% in every season from 2021–22 to 2025–26. The lowest is 2022–23 moneyline at 98.79%.
  - A lineage guard covers the module and both store paths.
  - Every closing and opening spread source is correctly signed.
- **Not covered:**
  - opening lines for 2023–24 and for 2022–23 after 2023-01-16;
  - opening moneylines before 2024–25;
  - per-quote timestamps for every source except The Odds API consensus.

## Use rule

**Evaluation only.** No training, feature, calibration or selection code may read this store or import the module. `tests/test_market_eval_lineage.py` scans `src/bil` for imports of `market_eval*` and for the strings `market_eval` and `market-eval`. The allow-list holds only the store modules and the #489 evaluator. Market lines are also not pregame inputs. Most sources have no quote clock, and a closing line is by definition known only at tip.

## Sources and rights

The maintainer chose this route on 2026-12-16 (ADR-0084). The free open copies are used privately for noncommercial research, with no redistribution, as in ADR-0082. ESPN-derived copies are allowed as gap fill only. No money was spent, and no agent requested an ESPN, `*.nba.com` or Sports Reference host.

| `source_id` | File(s), pin | Markets | Seasons | Rights (**Documented**) |
| --- | --- | --- | --- | --- |
| `sbr_xlsx` | SportsBookReviewsOnline season workbooks, Wayback captures from 2023-01-23 (`id_` raw bytes). The 2021–22 file is byte-identical to `kyleskom/NBA-Machine-Learning-Sports-Betting@fdf3bb8`. | Open and close spread and total; one moneyline column (closing, **Inferred**: it matches the closing favourite on 99–100% of games). | 2014–15 to 2021–22; 2022–23 only to 2023-01-16 (664 games). | SBR terms (Wayback copy, 2024-04-21): "You may not use or reproduce any content or materials on our website without our express written consent." The live host was never fetched. |
| `oddsapi_consensus` | `sportsdataverse/hoopR-nba-data@07d02d1` `nba/betting_lines/closing_lines_odds_api.parquet` | Close spread and total, the median across books. | 2019–20 bubble to 2025–26 | README: the CC BY license "doesn't cover betting lines or odds". The Odds API terms bar redistribution as a raw data product. |
| `flashscore_consensus` | `minmaxxxer` Hugging Face datasets `nba-closing-lines-ats-2024-25@590ecd2`, `-2025-26@e0e54a9` | Open and close spread and total; moneyline as a no-vig win probability. | 2024–25, 2025–26 | Dataset card: CC BY 4.0. Upstream bookmaker rights are not asserted. |
| `yahoo_betmgm` | `csdurfee/scrape_yahoo_odds@f1928af` `yahoo_scrapes/{2021..2024}/odds.csv` | Close spread, total and moneyline (BetMGM as shown on Yahoo). | 2021–22 to 2024–25 | No license on GitHub; the Kaggle mirror says CC BY-SA 4.0. Neither clears Yahoo/BetMGM rights. |
| `espn_draftkings`, `espn_espnbet` | `llimllib/nba_data@5e0a866` `betting_lines`, exported from its published DuckDB (export SHA-256 pinned). Only providers 100 and 58 are read. | Open and close spread, total and moneyline. | 2025–26 | No license; built from ESPN's odds API. Disney terms limit automated extraction. **Gap fill only.** |

The SHA-256 and byte size of every file are in `SOURCES` in the module. `pin` refuses any byte that does not match. `pin --download` fetches only from `raw.githubusercontent.com`, `huggingface.co` and `web.archive.org` over HTTPS. A redirect may lead only to those hosts or to Hugging Face's own CDN (`*.hf.co`, `*.huggingface.co`). Re-downloading the SBR 2021–22, hoopR, minmaxxxer 2025–26 and Yahoo 2024–25 files reproduced the pinned bytes. The llimllib export has no stable URL; it is pinned from the swarm's copy, with the export query recorded.

### Not used

| Route | Why (**Documented** unless noted) |
| --- | --- |
| Covers, OddsShark, OddsPortal, ScoresAndOdds, VegasInsider, Action Network, sportsbookreview.com, DonBest | Their terms ban scraping or automated collection. sportsbookreview.com's robots.txt also disallows `/archive/`. |
| KillerSports/SDQL, TeamRankings | Terms couldn't be read, or are paid and bar storage without consent. |
| Kaggle datasets | Kaggle's terms prohibit automated download. Open-host equivalents were used instead. |
| ESPN core API directly | Agents may not request ESPN hosts. Historical coverage is uneven (**Inferred** from third-party censuses). |
| flancast90 `nba_archive_10Y.json` (MIT) | A re-scrape of the same SBR source, with 933–936 swapped close spread/total rows. The original workbooks were used instead. |
| `kyleskom` `OddsData.sqlite` | SBR-derived. Its tables up to 2021–22 store **opening**, not closing, lines (the phase-2 verifiers corrected phase 1 on this). No 2025–26 after 2026-01-07. |
| hoopR `games-archive.json` | No documented book or open/close phase. |
| The Odds API ($119 for one month, about 250k–470k credits), DunkAPI ($349), Olivier Sports Data ($249/$299), Odds Warehouse ($99) | Paid. Not bought. Olivier World ($299) is the only single purchase documented to cover 2014–26 opening and closing lines in all three markets. Odds Warehouse has no moneyline and no research license. |

## Ingest contract

- **Store.** Raw files are content-addressed and read-only (0444, written with fsync) under `objects/`, and listed in `pins.json`. The build re-verifies every object's SHA-256.
- **Keys.** Every quote is joined to a canonical NBA `game_id` from `data/raw/m12-sdv/nba_schedule_{2015..2026}.parquet`. The denominator is regular season, play-in, playoffs and the NBA Cup final, NBA teams only. Join paths:
  - The Odds API: ESPN event ID through the confidence-1 crosswalk. 10 rows fall back to the ESPN schedule's date and teams.
  - Yahoo: Yahoo game ID through the crosswalk.
  - SBR's `Final` scores are checked against the canonical scores. 3 games differ by one point, all SBR typos with the right teams; they are counted and kept.
  - llimllib: NBA `game_id` directly.
  - SBR and minmaxxxer: ET date plus teams. Only 2 SBR games need ±1 day of slack. A neutral-site pair listed home-first is swapped onto the canonical orientation.

  Ambiguous joins are rejected.
- **Signs.** `home_spread` is negative when the home team is favoured. SBR's unsigned spread sits on the favourite's row and the total on the other row. Column by column, the value ≥ 100 is the total, which handles the open-to-close carrier flips. `pk` is 0. A pick'em next to an unreadable total keeps the spread and drops the total; anything else ambiguous is dropped and counted. hoopR's `home_team_spread` is the negation of `home_point`; the build uses `home_point`.
- **Clocks.** Only The Odds API rows carry a quote clock. A row is kept only when `snapshot < commence_time`, giving `clock_basis = snapshot_before_oddsapi_commence`. 93 rows failed and were rejected. **Documented** (phase-2 verifier): Odds API `commence_time` is usually the scheduled tip plus 10 minutes, so "close" is roughly the scheduled tip. Every other source is `source_label_only`.
- **Rejections and flags.** Each is counted in `coverage.json` and none is repaired.
  - **Rejected rows:**
    - hoopR's single `flipped` match;
    - unknown ESPN IDs;
    - per-source duplicates that conflict (identical duplicates collapse);
    - spreads beyond ±25 and totals outside 150–300;
    - a spread of 3 or more points whose favourite disagrees with the same quote's moneyline;
    - a Yahoo spread or total that doesn't match the row's own pregame summary (`pregame_odds`, for example `-5.5, O/U 221.5`). Some rows store a live line instead. This drops 26 spreads and 109 totals; 2 rows without a summary lose both. Their moneylines are kept.
  - **Flagged on the 2026-12-16 build** (all excluded from the line of record):
    - 4 minmaxxxer opening quotes and 2 SBR closing quotes, for the spread/moneyline favourite conflict;
    - 2 SBR opening totals: 1955.5, a known SBR typo, and 130.5.
- **Line of record.** One line per game, market and phase, chosen by a precedence fixed before any comparison with BIL:
  - close spread and total: Odds API consensus, then minmaxxxer, Yahoo/BetMGM, SBR, DraftKings, ESPN BET;
  - close moneyline: minmaxxxer, then Yahoo, SBR, DraftKings, ESPN BET;
  - open spread and total: SBR, then minmaxxxer, DraftKings, ESPN BET;
  - open moneyline: minmaxxxer, then DraftKings, ESPN BET.

  Outliers are judged against a voting pool. When any non-ESPN source has a usable quote, the pool is the non-ESPN sources only, and ESPN-derived books neither vote nor compete. A pool member is skipped when it sits more than 3 points (spread), 6 points (total) or 0.15 (win probability) from the median of the whole pool, itself included. This needs at least three quotes; with fewer, the precedence decides alone. If every member is an outlier, no line is emitted and the case is counted. Each line records its source, whether it is ESPN-derived, the number of sources and the largest disagreement.

## Coverage of the build

Line-of-record coverage as a percentage of canonical games. **Documented:** computed by the build.

| Season | Games | Close spread | Close total | Close ML | Open spread | Open total | Open ML |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2014–15 | 1,311 | 100.0 | 100.0 | 100.0 | 99.92 | 99.92 | 0 |
| 2015–16 | 1,316 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 0 |
| 2016–17 | 1,309 | 100.0 | 100.0 | 100.0 | 100.0 | 99.92 | 0 |
| 2017–18 | 1,312 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 0 |
| 2018–19 | 1,312 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 0 |
| 2019–20 | 1,143 | 99.83 | 99.91 | 99.91 | 99.83 | 99.83 | 0 |
| 2020–21 | 1,171 | 100.0 | 100.0 | 99.91 | 99.66 | 99.66 | 0 |
| 2021–22 | 1,323 | 100.0 | 100.0 | 100.0 | 99.70 | 99.70 | 0 |
| 2022–23 | 1,320 | 100.0 | 100.0 | 98.79 | 50.08 | 50.00 | 0 |
| 2023–24 | 1,319 | 100.0 | 100.0 | 99.92 | 0 | 0 | 0 |
| 2024–25 | 1,321 | 100.0 | 100.0 | 100.0 | 99.24 | 99.47 | 99.24 |
| 2025–26 | 1,322 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 |

Two games from 2014–26 have no closing spread of record, both in 2019–20 with SBR as the only source. LAC–HOU on 2019-12-19 has a blank SBR close cell. DET–NOP on 2020-01-13 is flagged because its spread contradicts its moneyline. ESPN-derived rows are the line of record for 30 of 76,009 lines, all in 2025–26, and each is the only quote for its game, market and phase.

## Quality checks

**Sign.** The correlation between each source's home spread and the final home margin is −0.43 to −0.52 for every source and phase. The closing line of record is at −0.467 (n = 15,474). The build fails (exit 2) if any source with at least 30 games has a correlation ≥ 0.

**Cross-source agreement.** Closing lines on shared games:

| Pair | Market | n | Median abs Δ | Δ ≤ 0.5 | Δ ≤ 1 |
| --- | --- | ---: | ---: | ---: | ---: |
| Odds API vs SBR | spread | 3,270 | 0 | 97.6% | 99.3% |
| Odds API vs minmaxxxer | spread | 2,601 | 0 | 98.1% | 99.5% |
| Odds API vs Yahoo/BetMGM | spread | 5,172 | 0.25 | 95.9% | 98.9% |
| Odds API vs DraftKings | spread | 1,058 | 0 | 98.2% | 99.5% |
| Odds API vs SBR | total | 3,271 | 0 | 93.7% | 98.8% |
| Odds API vs Yahoo/BetMGM | total | 5,092 | 0.5 | 86.1% | 97.2% |

**Inferred:** single-book Yahoo totals sit further from consensus than the other sources, even after the pregame check (14 differences over 3 points, down from 79 before it). The precedence ranks Yahoo after both consensus sources. **Documented** (phase-2 verifiers): the hoopR file and llimllib's consensus rows share one upstream, as do flancast90 and SBR. Agreement between those is not corroboration, so neither duplicate was ingested.

## Known gaps and caveats

- **Opening lines:** none for 2023–24, and none for 2022–23 after 2023-01-16. No free source covers them. Paid routes are above.
- **Opening moneylines:** only 2024–26.
- **"Open" and "close" mean different things per source.** SBR names no book and gives no clock (**Unknown**). minmaxxxer's "close" is the latest consensus it collected. Yahoo shows BetMGM's last pregame line. Only The Odds API rows have a snapshot clock. Residual analyses should stratify by `source_id`.
- **Near pick'em.** On about 9 such games the Odds API consensus and SBR disagree on the favourite by about a point, for example 0022100190: Odds API +1.0, SBR −2.0, Yahoo −2.5. The outlier tolerance keeps the Odds API line. Sign-sensitive analyses of close games should allow for this.
- **2019–20.** The bubble games are neutral-site. SBR lists them N/N, and all of them joined without a swap.
- **Rights.** Every source except minmaxxxer lacks a license that covers the odds. Use stays private and noncommercial with no redistribution (ADR-0084). Nothing from the store may be published row by row.

## How the sources were found

On 2026-12-15 the maintainer asked for a free swarm of up to 30 Paseo Ember agents:

- **Phase 1:** 13 researchers covered SBR, SBR mirrors, GitHub betting repos, broad GitHub search, academic repositories, Kaggle metadata, ESPN odds documentation, local SportsDataverse files, The Odds API, other paid APIs, free-site terms, packages, and closing-line provenance.
- **Phase 2:** 8 fresh-context verifiers re-derived licenses, hashes and coverage for hoopR, llimllib, minmaxxxer, Yahoo, SBR and the paid vendors, plus two independent cross-source studies.

The verifiers corrected several phase-1 claims:

- the hoopR odds-rights exclusion is in its README, not its LICENSE file;
- the kyleskom tables up to 2021–22 hold opening lines;
- the Yahoo rows were misfiled between season files, not misdated;
- Odds API `commence_time` is the scheduled tip plus 10 minutes;
- the "30% swapped" SBR claim was a parser artefact;
- a "Los Angeles Clippers"/"LA Clippers" alias broke joins.

On 2026-12-16 the maintainer stopped Ember use. The lead wrote the ingest and the build. A fresh Claude reviewer (Opus) then found two blockers in line-of-record selection. With exactly three sources, one bad Yahoo quote could knock out the two that agreed, which cost 6 closing lines and gave 4 totals the wrong source. ESPN books could also vote out a non-ESPN opener. It also found the Yahoo live-line rows. All three were fixed in `d17305b`, with regression tests. Agent outputs were never committed. The pinned bytes are the swarm's downloads, re-verified by SHA-256, and spot-checked by re-download.

## Runbook

```sh
uv run python -m bil.data.market_eval_history pin \
  --store data/raw/external/market-eval/historical-671 --from <dir-with-copies> [--download]
uv run python -m bil.data.market_eval_history build \
  --store data/raw/external/market-eval/historical-671 \
  --schedule-root data/raw/m12-sdv --out data/processed/market-eval-671/<new-build-id>
uv run python -m bil.data.market_eval_history report --build data/processed/market-eval-671/<build-id>
```

`build` refuses a non-empty output directory. It exits 2 if the acceptance floor or the sign check fails. Rebuilds are byte-deterministic: two builds of the same pins gave identical `quotes`, `lines` and `coverage` SHA-256.
