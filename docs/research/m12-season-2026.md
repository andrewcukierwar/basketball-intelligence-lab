# 2026-27 season-to-date dataset (#861)

**Evidence class: Inferred.** This is a data build. No model forecast was made for a 2026-27 game,
and nothing here compares a forecast with a result.

The M12 candidates read files whose hashes are pinned in frozen code, and those pins stop at
2025-26. This dataset adds the 2026-27 counterpart of every such file, for the 434 regular-season
games from October 20 to December 21, 2026. All pins and audit numbers are in
[m12-season-2026.json](m12-season-2026.json).

## Result

| Check | Result |
| --- | --- |
| Games with box scores, play-by-play, shots, schedule and matchups | 434 of 434 |
| Games with usable possessions | 374 of 434 (86.2%) |
| Possession accounting checks | 28 checks, 0 violations |
| Schedule rows compared with the existing release | 684 rows, 0 differences |
| Columns missing, changed in type or newly empty, except as listed in [Known gaps](#known-gaps) | 0 |
| NaN or infinite values | 0 |
| Earlier rows changed by later games | 0 (see [Clocks](#clocks)) |
| Games with an official injury report 30 minutes before the tip | 434 of 434 |
| Team sides with a submitted report at that time | 848 of 868 (97.7%) |
| Games with opening and closing lines, evaluation only | 434 of 434 |

## How it is built

`bil.data.sdv_live` captures 13 files from GitHub-published mirrors (SportsDataverse releases and
llimllib/nba_data) and rewrites play-by-play and shots in the archive format the frozen parser
reads. No NBA host is contacted. `bil.data.season_extension` then runs the existing builders in a
separate *overlay* folder: links to the original data plus the new files. `register` adds the new
pins to the frozen modules in memory, for one process, after checking every hash. No frozen source
file and no existing data file changes. `bil.models.m12_live_ratings` adds a 2026-27 fold to the
#684 ratings with their frozen settings.

## Does the new path match the old one?

2025-26 was built both ways, because its reviewed build used other sources.

- **Play-by-play:** 621,881 of 621,887 archive rows have a match in the mirror.
- **Shots:** 219,159 of 219,160 match. The shot-zone rule agrees with the archive on all 657,388
  shots from 2023-24 to 2025-26. `SHOT_ZONE_AREA`
  follows a rule that matches all 858,967 shots of 2012-13 and 2023-24 to 2025-26 (#933).
- **Possessions:** on the 1,123 games both builds accept, 2,244 of 2,246 team-game possession counts
  are equal and two differ by one. Court time is identical for all 24,327 player-games.
- **#684 ratings:** the extension code reproduces all 106,557 rows for 2025-26 byte for byte.

## Games without possessions

60 games are quarantined, for these reasons:

| Reason | Games |
| --- | --- |
| A name or an unlabelled jump ball the parser cannot settle | 48 |
| An action label the parser does not know | 6 |
| Parser error | 3 |
| Period score, missing period end, or unresolved substitution | 1 each |

The archive's liveData feed settled most such games in 2025-26, where 99% were accepted. No mirror
carries it for this season. The same path accepts 91% of 2025-26. 2017-18, a training season, has
86%.

These games are still forecast, and their box scores, matchups and results are used. Only their
possessions are missing from the ratings. Acceptance ranges from 69% to 97% by team, so some teams'
possession ratings rest on less evidence.

Three repairs were tried and rejected. SportsDataverse's own possession labels are right about 80%
of the time on blank jump balls. A rule using the next turnover was right 224 times and wrong 280.
ESPN's play-by-play agrees on every named jump ball but does not name the blank ones.

## Clocks

- **Later games change nothing.** The extension was also built as of December 3 and December 16.
  Rows for the same games are identical in every derived table and every column of the possession
  panel, including the luck targets. The #684 ratings were compared for December 3. Matchup and
  player-game sums agree within 1e-9.
- **Printed names use the past only.** The frozen parser normally learns names from the whole
  season's play-by-play. That made a few early games readable only because of later ones, which also
  moved their luck targets. Each game now uses each listed player's own name and the forms printed by the
  game's date.
- **Injury reports** use the time printed on the NBA's own report. Every one used is at or before 30
  minutes ahead of ESPN's scheduled tip. The median age at the cutoff is 0 minutes and the 90th
  percentile is 30. In 2025-26 the rate of team sides without a report was 1.1%; this season it is
  2.3%. The #669 ledger has no 2026-27 file, so these SportsDataverse reports are the only source.
- **Roster moves** come from the feed the maintainer's scheduled job already captures. The reviewed
  table ends November 28; 20 later moves were added and no reviewed row was changed. Two reviewed
  rows are no longer in the feed, and the feed has two older rows the table lacks. Both are left.
- **SportsDataverse current impact** dates each rating and its last game, and every rating follows
  its last game. The file was downloaded on December 22, so whether the publisher later revised an
  old rating cannot be checked. The same is true of earlier seasons.

## Known gaps

- The play-by-play does not name the fouled player, so fouls drawn by type stay blank in the feature
  tables. Each player's total comes from the box score instead, in
  `processed/season-fields-v1/fouls_drawn.parquet` (#933). No #864 candidate reads them.
- Player-games without a matchup row are mostly the newest night's, which the source publishes later.
  Without that night, 0.5% lack one on 23 December, against 0.2% in 2025-26. The build's summary now
  counts the newest night separately as `not_yet_published`.
- `processed/season-fields-v1/game_flags.parquet` names each neutral-site game and NBA Cup stage, from
  ESPN's schedule. The box logs leave `home` blank for both teams at a neutral site.
- No college file covers this season's rookies. They have draft position, age and body size.
- Synergy profiles exist only through 2025-26. The models already use prior seasons only.

## Market lines

`bil.data.market_eval_season` holds one DraftKings open and close per game, published by
llimllib/nba_data from ESPN. ADR-0084 allows that source as gap fill for private evaluation. For
this season it is the only one with every game. The spread and moneyline name the same favourite in
all 434. The file gives no time for either line. It is stored outside the overlay, and the lineage
test forbids any model or data code from importing it.

## Reproduce

```sh
python -m bil.data.season_audit <extension> --earlier <cut> <cut> --output audit.json
python -m bil.data.market_eval_season <folder> --season-end 2027 --team-logs <team logs>
pytest -q tests/test_season_2026.py
```

`season_extension.build` takes the capture, the roster feed, the old panel cache and the last day to
include. It runs in about 45 seconds on the Mac mini, and the ratings fold in about 95.
