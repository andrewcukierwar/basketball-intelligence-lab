# Dated age and league opportunity features

The #244 preparation run spans 2021–22 through 2024–25. It uses the three preceding box-log seasons at every opening, with first input season 2018–19. The source versions come from the frozen #30 and #36 box contracts. The chosen scope supplies a complete three-season warm-up at every opening and two later exposed seasons for a next-game comparison. Any extension requires separately pinned inputs.

The keys are Eastern played date and NBA player ID. An origin is local midnight before any game that date. Prior positive-minute appearances determine the player universe and counts. A player's first date of appearance uses the base model's fallback until prior evidence exists. The history column identifies players first observed in the current season within the available window. This is a rookie-history proxy. Sparse history is defined descriptively as fewer than 20 positive-minute appearances. Neither diagnostic is a fitted threshold.

Age is continuous on the Eastern origin date. The exact #217 ledger is capture-bound retrospective evidence. Missing, conflicting and invalid verified ages produce nulls with separate status codes. The ledger supplies birthdates, while the eligible earlier box appearances supply player history. [Identity source contract](player-age-roster-inputs.md)

The league table includes separate season-to-date and three-prior-seasons-plus-current totals. Both use strictly earlier opportunities with the existing Skills numerators and denominators. Regular-season and playoff opportunities enter in their original chronology. Counts preserve missing components and zero opportunities separately, with the last positive-denominator observation per feature. The panel supplies inputs for #243. The frozen Skills runs and configurations remain the comparisons for that later experiment.

## Measured coverage

| Season | Dates | Player origins | Verified ages | Missing ID | First observed this season | Fewer than 20 appearances | League feature origins |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2021–22 | 210 | 181,147 | 171,184 | 9,963 | 22,387 | 40,928 | 5,460 |
| 2022–23 | 209 | 177,595 | 166,966 | 10,629 | 15,411 | 42,050 | 5,434 |
| 2023–24 | 204 | 177,345 | 165,806 | 11,539 | 17,205 | 44,273 | 5,304 |
| 2024–25 | 210 | 190,318 | 177,413 | 12,905 | 18,328 | 48,595 | 5,460 |
| Total | 833 | 726,405 | 681,369 | 45,036 | 73,331 | 175,846 | 21,658 |

The features span October 19, 2021 to June 22, 2025, cover 1,175 distinct players, and flag 424 distinct players at one or more origins as first observed that season. Age was verified on 93.8% of player origins. Every missing age came from an NBA ID absent from the ledger. The exported age and league keys were unique, null age values agreed with the fallbacks, and every populated league observation date preceded its cutoff.

The executed build was commit `23168df8312b07fa803f559006dc5c62db5ed73c`. The private manifest at `data/processed/skill-age-era/issue-244-v1/manifest.json` has SHA-256 `0324a0a5a1a2396c9ed22b56fa46b49aa3773ad74f0919baca44550a27d6d4c0`. It pins the 7 box sources, the #217 ledger, and both output Parquets.

| Output | SHA-256 |
| --- | --- |
| `player-origins.parquet` | `1cf8a886f93fbe51f7d84501648f7a93188657188ad873c51c7e4a700a85b86c` |
| `league-opportunities.parquet` | `124fd205271d57f84a1415d74820dae4a9710f564ae6474d704b43320e153a12` |
