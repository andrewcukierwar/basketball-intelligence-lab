# Two-way, 10-day and G League ledger (#939)

**Evidence:** ledger **Original**, from the league's public list and its injury reports. Test: `retrospective_exposed`, `prospective_claim: false`, **Experimental**, [written before scoring](contract-ledger-939-protocol.md). **Nothing is adopted.**

**The ledger is built and agrees with the injury reports. It does not improve v10's minutes.**

## Ledger (`data/processed/contract-ledger-939-v2`)

- **`spells.parquet`:** 5,940 contract spells from July 2015 to December 24, 2026: 1,090 two-way, 775 10-day and 4,075 others, each with its first and last day and how it ended.
- **`marks.parquet`:** 22,307 player-games from 2018-19 to 2025-26 that the day's last injury report puts in the G League.

**Check.** Of the player-games that the reports call two-way, the ledger has an open two-way contract with that team for:

| 2019-20 | 2020-21 | 2021-22 | 2022-23 | 2023-24 | 2024-25 | 2025-26 |
| --- | --- | --- | --- | --- | --- | --- |
| 91.9% | 98.9% | 97.3% | 96.1% | 92.0% | 94.4% | 94.5% |

Most of the rest have no open contract in the ledger. **Inferred:** many are second years of two-way contracts, since the list does not say how long a contract runs and the ledger ends each on June 30.

**What the list does not have**
- Training-camp signings. Their waivers are there: 1,919 waivers fit no open contract.
- Exhibit 10 contracts by name, G League assignments and recalls, and the end of a contract. The marks replace assignments only on game days, and only when the player is on the report.
- Hours. An entry counts from the next day. When a team adds and waives a player on one day, the waiver is taken as the later: none of those 41 players appeared for the team in the next 60 days.

**Unmatched names.** `injury-unified-v1` (#935) had already matched all but 17 names in 2.4 million report rows. No alias was added here.

## Minutes

Misplaced minutes per team game with at least one such player. The arm `contract` learns, per group and from earlier seasons, how many minutes these players really get.

| Team games with | 2019-20 to 2022-23 | 2023-24 to 2025-26 |
| --- | --- | --- |
| Any of them | +0.01 [−0.03, 0.05] | +0.05 [−0.02, 0.13] |
| A two-way player marked in the last game | −0.38 [−0.53, −0.25] | −0.09 [−0.35, 0.19] |
| A two-way player not marked | +0.08 [0.04, 0.11] | +0.10 [0.04, 0.17] |
| A 10-day player | +0.27 [0.14, 0.42] | +0.35 [0.14, 0.57] |
| **A player back from assignment** | **−0.53 [−0.68, −0.37]** | **−0.50 [−0.71, −0.31]** |
| April | +0.11 [−0.00, 0.22] | +0.36 [0.13, 0.64] |
| Three or more regulars out | +0.28 [−0.04, 0.57] | +1.59 [0.80, 2.44] |

- **The arm fails its rule** (7,112 judging team games, 99% interval up to +0.06). In April and in injury waves, where the issue hoped for a gain, it does harm.
- **10-day players get more than v10 gives them** (11.3 minutes against 7.7 since 2023-24), but adding the average to each of them misplaces more minutes than it corrects. Most play little and a few play a lot.
- **A lead:** v10 gives players back from a G League assignment about 1.2 to 1.5 minutes too many, and lowering them helps in both periods. It concerns about one team game in eight of these. It was picked after seeing the results, so it needs its own test.

**Corrections.** Everything was built and scored three times, and no conclusion changed. The first time, a G League mark stayed when a newer report of the same day gave another reason. The second time, a player added and waived on one day stayed on the team, a claimed player lost his kind of contract, and April 2021 was left out without saying so. An independent review found these.
