# BigDataBall play-by-play assessment

Maintainer item 4 of 2026-11-28 asked for an investigation of BigDataBall before any purchase, with free data prioritized and **no purchase yet**. This note records what was checked and the smallest useful purchase option. Nothing was bought.

## Product, lineage and rights (read 2026-11-28)

Sources: the [2025–26 product page](https://www.bigdataball.com/datasets/nba/pbp/2025-2026/), the [datasets list](https://www.bigdataball.com/datasets), the [format-change note](https://www.bigdataball.com/help/changes-in-nba-pbp/) and the [terms of service](https://www.bigdataball.com/tos/), last updated 2024-07-03. All Documented as stated by the vendor.

| Question | Finding |
| --- | --- |
| Product and price | Documented: one CSV file per season plus per-game files, regular season and playoffs. Each historical NBA season is listed at $40 ($20 on sale). Passes are a $25 one-off and a $160 season pass ($80 on sale). |
| Fields | Documented: events with five-player lineups for each team (`a1`–`a5`, `h1`–`h5`, as names), clock, scores, shot coordinates and distance. From 2025–26 the format adds `team_possession`, `time_actual`, qualifiers and `official_id`. Earlier seasons keep the old format, which has no populated possession field in the sample below. |
| Lineage | Documented: not disclosed. The product pages do not name NBA.com as the source. The format-change note attributes the switch to disabled sources. Inferred: treat it as NBA-derived and unverified. |
| Lineups | Documented: reconstructed by the vendor from substitution events. |
| Rights | Documented: personal, non-commercial use. One copy on a single device. No resale. The terms do not address derived works or publishing aggregate results. No refunds on historical datasets. |

## Free-sample check (2017–18, Experimental)

The CRAN package [BasketballAnalyzeR](https://cran.r-project.org/package=BasketballAnalyzeR) 0.8.1 (GPL ≥ 2) bundles `PbP.BDB`. It holds 37,430 rows of BigDataBall play-by-play covering all 82 Golden State regular-season games of 2017–18. The package tarball SHA-256 is `90a1eabbbf21c95bd734cfc5c82f2b7fbe4ae035fc27792dbe6481e15daf907b`. The data were read without running package code.

- **Overlap (Experimental).** The 82 games include 11 of the 163 regular-season games quarantined in the #99 build (`issue-99-order-repair-v2-c`).
- **Plus-minus check (Experimental).** Each score change was credited to the ten players the row lists on court. Names were mapped to NBA person IDs through the same game's V3 `playerNameI` and `playerName`, then compared with official box plus-minus.
  - The result matches in 0 of 82 games, including the 71 games BIL already reconciles exactly. Per-player gaps are small (±1–4 in the inspected games), which points to lineup timing at same-clock substitutions and free throws (Inferred).
  - The plus-minus derivation here is simpler than BIL's, which orders substitutions within free-throw sequences. So the result shows that BigDataBall's lineups cannot be used as-is under BIL's exact reconciliation checks. It does not show them to be wrong.
- **Possession field (Experimental).** The sample's `possession` column is empty, so possession ownership cannot be corroborated from pre-2025–26 files.

## Assessment

**No purchase is recommended now (Inferred).**
- BigDataBall's lineage is undisclosed (Documented) and probably NBA-derived (Inferred). At best it would be one more ADR-0044 T2 corroborator, like the free Bill Mill and Bentes files already pinned.
- The free sample does not reconcile to official plus-minus without extra lineup-timing logic (Experimental).
- Its pre-2025–26 files carry no possession field (Experimental, from the 2017–18 sample).
- The terms leave publication of derived results unaddressed (Documented).
- Free evidence already covers the main gap (Experimental, from earlier runs). Bill Mill's V3-derived events match box totals in 154 of the 163 quarantined 2017–18 games (#174). deep_rapm's MIT V3 parser reproduces team points in 119 of them ([engine comparison](v3-native-engine-comparison.md)).

**Smallest useful purchase, if wanted later:** the single 2017–18 historical play-by-play season at $40 list ($20 on sale).
- **The cheaper $25 one-off pass.** The pages read do not say what it covers, so it is not established as including the 2017–18 season. The season file is the cheapest option confirmed to contain it. Confirm with the vendor before buying either. It would test BigDataBall on all 163 quarantined 2017–18 games. Buy it only if the free V3 path for #163 fails, and only after confirming that the terms allow publishing aggregate research results. The four near-threshold playoff cohorts (#162) would each be another single-season file. Playoff recovery is optional under ADR-0045.
