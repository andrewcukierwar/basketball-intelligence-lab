# The live season takes the recovery build

- **Date:** 2026-12-25
- **Status:** Approved and merged (#962)
- **Related issues:** #933, #931, tracker #947; ADR-0132

## Objective

Move the live 2026-27 season from `v3r4` to `v3r5`, as the maintainer approved on 2026-12-25.

## Work done

- `bil.data.season_evidence` fetches this season's evidence each night, with a time limit and the night before as the fallback.
- `season_extension` builds `v3r5` when it has evidence, else `v3r4`.
- A night that is made again uses exactly the evidence its receipt records, or none if it had none, and downloads nothing. Pruning keeps the evidence.
- The first review (Astra 6.3, medium) found that replays could fetch new evidence, that pruning would report the folder as unknown each day, and that evidence was accepted by file names alone. All are fixed with tests.

## Verification performed

| Check, on the download of December 25 | Result |
| --- | --- |
| Regular-season games accepted | 442 of 452 (97.8%), against 390 (86.3%) |
| Games lost against `v3r4` | None. 191 possessions of 78 games are numbered anew |
| Evidence of December 24 against December 25 | The same 86,753 possessions |
| Time | 6 seconds to fetch, 75 to build |

## Next actions

- Install the runner at the merged commit and run the first night with `--accept-lost-rows`.
- The box score of game 0022600432 is still unfinished at the source, so that game stays out.

## First live night

Installed on 2026-12-25 at `7e56cc08`; the first nightly used `--accept-lost-rows` and accepted 97.8% of games. Every step passed. Against the last night on the old data, with the same injury reports, the five games moved by at most 0.3 points of margin, 0.9 percentage points of win chance and 0.3 points of total; whether that is more accurate was not measured. The site build then failed: in the newly accepted game 0022600309 a player has one possession and 0.0 minutes in the box score, so has credit but no entry in the site's list of players with minutes. The site now takes each player's team from the whole log. Fixed in #964. The job was reinstalled at `766cc304`; its nightly gave the same forecasts and rebuilt the site at 13:02.
