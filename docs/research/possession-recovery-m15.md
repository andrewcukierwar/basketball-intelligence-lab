# Recovering quarantined games from official evidence (M15)

- **Date:** 2026-12-24
- **Issues:** [#933](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/933), [#935](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/935), [#936](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/936), [#941](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/941), [#942](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/942)
- **Evidence class:** Original (method and data quality). No model was fitted or scored.

## Result

Nine recovered seasons, and 2025-26 as it was already built, meet both hard limits of [ADR-0022](../DECISIONS.md): at least 97% of games in
the regular season and in the playoffs, and at most 0.1% unresolved possessions. 2026-27 meets them so
far. Two seasons miss on playoff games alone.

| Season | Regular | Playoffs | Unresolved | Status | Games compared with rotations | Largest difference |
|---|---:|---:|---:|---|---:|---:|
| 1996-97 | 1,160 of 1,189 (97.6%) | 69 of 72 (95.8%) | 0.078% | playoffs below 97% | 366 | 4.9 s |
| 1997-98 | 1,165 of 1,189 (98.0%) | 70 of 71 (98.6%) | 0.045% | meets | 272 | 4.5 s |
| 1998-99 | 712 of 725 (98.2%) | 66 of 66 | 0.027% | meets | 115 | 3.7 s |
| 1999-00 | 1,167 of 1,189 (98.1%) | 75 of 75 | 0.027% | meets | 152 | 4.1 s |
| 2000-01 | 1,170 of 1,189 (98.4%) | 70 of 71 (98.6%) | 0.033% | meets, warning | 322 | 3.2 s |
| 2001-02 | 1,176 of 1,189 (98.9%) | 71 of 71 | 0.029% | meets | 222 | 3.2 s |
| 2002-03 | 1,182 of 1,189 (99.4%) | 85 of 88 (96.6%) | 0.034% | playoffs below 97% | 181 | 4.2 s |
| 2003-04 | 1,179 of 1,189 (99.2%) | 80 of 82 (97.6%) | 0.029% | meets | 48 | 1.8 s |
| 2011-12 | 988 of 990 (99.8%) | 83 of 84 (98.8%) | 0.031% | meets | 348 | 4.6 s |
| 2013-14 | 1,225 of 1,230 (99.6%) | 88 of 89 (98.9%) | 0.028% | meets, warning | 244 | 5.1 s |
| 2017-18 | 1,223 of 1,230 (99.4%) | 82 of 82 | 0.096% | meets, warning | 1,302 | 4.3 s |
| 2025-26 | 1,221 of 1,230 (99.3%) | 84 of 85 (98.8%) | 0.062% | meets (existing build) | 1,296 | 5.6 s |
| 2026-27 to Dec 23 | 442 of 452 (97.8%) | | 0.058% | meets so far | 423 | 5.1 s |

- Every accepted game passes every frozen check: 27 for each older season, 28 for 2026-27. No check
  or threshold changed. No game accepted before was lost.
- "Largest difference" is the most seconds in which any one player is on court in one source and not in
  the other, over all games compared with the NBA's `gamerotation` feed. The older builds never read it.
- The warnings are misses of ADR-0022's targets, not of its limits. In the 2000-01 and 2013-14 playoffs
  the misses are one overtime game each. The 2017-18 regular season alone is at 0.102% unresolved.
- 2017-18 is close to the limit: 246 of 256,532 possessions, where 256 are allowed. Most of what is
  left are plays missing from every log.

## Method

A game fails when its log contradicts the box score. `bil.data.pilot_recovery` changes only the inputs
of such a game, from official evidence, and then runs the unchanged builder and all of its checks again.

| Repair | Evidence |
|---|---|
| Charlotte's team ID in 1996-2002, players' older IDs | the box score's own teams and names |
| Missing or misplaced period starts and ends | the period lengths |
| V3's period scores | the official line score, if it adds up to the final |
| Impossible box plus-minus | the V3 box, only where a team's old values cannot add up to five times its margin and the new ones do |
| Wrong play labels | the text and count on the row, and the plays around it |
| Order of plays | entry numbers, data.nba.com's own sequence, and rebounds placed behind their misses |

**When the evidence does not decide, nothing is decided.** All orders that pass are compared. A
possession that another order tells differently, with as good a claim, is marked unresolved. The
players who start each period must match the NBA's list of starters. Each build's manifest lists every
repair by game, and the hashes and source commit of the evidence.

**2026-27** has no V2 log and no liveData, so its plays come from V3's text. The new event source `v3r5`
fills gaps in that text: a blank jump ball goes to the team that made the next play, and a name that
fits two teammates to the one who was on court. On 2020-26, where liveData shows the truth, the
jump-ball rule was right 343 of 344 times and left 44 undecided. Those games stay out.

## Limits

- The rotation feed covers all games only from 2015-16. Before that 10 to 30% of a season can be compared.
- In 2026-27, 12 accepted games use a player's name from that feed, so they are left out of the comparison.
- Ten games of 2026-27 stay out: four with unreadable text, two with a lost missed shot, and four that
  contradict the box. Coverage by team is uneven only by chance so far: the lowest is 27 of 29 games.
- In 1996-97 one team still has 91.5% of its games, and 17 games use a corrected plus-minus.
- The plays that recovery relabels or reorders are still the log's plays. None is invented.
- Meeting these limits makes a season eligible. It does not add it to any training set:
  the bronze tier of 1996-2002 (ADR-0068) and every frozen model are unchanged, and none reads the new
  builds.

## Making it again

```sh
uv run python -m bil.data.stats_mirror --help        # the evidence tables, from a pinned commit
uv run python -m bil.data.pilot build SNAPSHOT OUTPUT --same-clock-rule --free-throw-miss-rule \
    --control-ownership --recovery TABLES --code-commit COMMIT
uv run python -m bil.data.pilot check OUTPUT SNAPSHOT --recovery TABLES
uv run python scripts/season_quality.py AUDIT --build OUTPUT SNAPSHOT --run-checks --recovery TABLES
uv run python scripts/rotation_audit.py OUTPUT TABLES
```

Builds are in `data/processed/<season>/issue-935-recovery-v1`, with their audits beside them, from commit
`14ba8d0e`. The evidence tables are in `data/raw/stats-mirror-936-v2`: NBA.com via SportsDataverse
[hoopR-nba-stats-raw](https://github.com/sportsdataverse/hoopR-nba-stats-raw), commit `0e62f44f`.
