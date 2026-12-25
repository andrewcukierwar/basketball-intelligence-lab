# Agent run: features for the recovered seasons, and the live season's missing fields

- **Date:** 2026-12-24
- **Status:** Completed; reviewed and merged as PR #953
- **Related issues:** #942, #933 (both stay open), #947
- **Branch:** `claude/issue-942-features`

## Objective and authorized scope

Finish #942's downstream rebuild, and #933's missing fields and drift diagnosis. Nothing live changes.

## Work completed

- `bil.features.recovered` builds `features-v2-2` and `possession-counts-v1`
  ([results](../research/recovered-features-942.md), ADR-0125).
- `sdv_live.area` fills `SHOT_ZONE_AREA`.
- The season extension writes `season-fields-v1`: neutral sites, NBA Cup stages and each player's fouls
  drawn. Its summary separates matchup rows that are not published yet, and the watchdog ignores those.
- [Drift note](../research/m12-season-2026-drift.md): the totals bias is mostly slower pace, and the home
  bias is within noise.

## Verification performed

| Check | Actual result |
| --- | --- |
| Rebuilt canonical seasons against the old store | 0 differing rows in 10 seasons, apart from the shot model's output |
| Shot areas against the archive | 858,967 of 858,967 |
| Live fields on the 23 December capture | 453 games, all with flags; 9,956 player-games, all with fouls drawn |
| Matchups on the same capture | 388 missing, of which 343 are the newest night's |

## Next actions

- The maintainer decides when the live runner takes this code and `v3r5`.
- Why 2017-18 is short in the rating panel is known; a new panel needs its own protocol.
