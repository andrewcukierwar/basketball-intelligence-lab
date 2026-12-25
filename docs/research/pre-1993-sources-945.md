# Box scores of 1946–93, the ABA and the Era-1 router (#945)

- **Date:** 2026-12-25
- **Status:** No box score of 1946–93 is held yet. The next step is the maintainer's.
- **Evidence class:** Documented for what was looked up, Inferred for the feasibility judgements.

## 1. NBA box scores, 1946-47 to 1992-93

| Source | What it has | Can an agent fetch it? |
| --- | --- | --- |
| NBA Stats (`LeagueGameLog`) | All 47 seasons, players and teams, in about 188 requests | No. The maintainer runs `scripts/capture_era1_nba_stats.py`. `/stats/` addresses time out from this Mac (#944) |
| `sportsdataverse/hoopR-nba-stats-raw` (CC-BY-4.0) | Its earliest folder is 1994 (`leaguegamelog`) | Yes, but nothing before 1993-94 |
| ESPN files of SportsDataverse | From 1993-94 | Yes, already held |
| Kaggle `eoinamoore/historical-nba-data-and-player-box-scores` (labelled CC0, version 589 of 2026-12-24, 1.9 GB) | `PlayerStatistics.csv` and `TeamStatistics.csv` from 1946-47, from nba.com, per its description | No. Kaggle's terms rule out automated downloads |
| Kaggle `wyattowalsh/basketball` (CC BY-SA 4.0) | From NBA Stats | No, same reason |
| GitHub, by repository and code search | Only copies derived from Basketball-Reference or without a licence | Not permitted (ADR-0051, ADR-0089) |

So there are two ways to the data, and both need the maintainer: the NBA Stats capture, once #944 shows
which connection works, or a download of the first Kaggle set from their own account. The Kaggle set
is the quicker one. Its labels do not settle the NBA's rights, so it would stay private like the other
sources. After a download:

1. Pin the version and the SHA-256 of each file.
2. Write a reader for its columns. `historical_box_era1` reads the NBA Stats format, so its rules on
   which statistics each era recorded carry over, but not its parser.
3. Compare 1993-96 with the rows already pinned, player by player, before trusting any earlier season.
4. Check the number of games of all 47 seasons against the official totals.

## 2. The ABA, 1967-68 to 1975-76

**Game box scores:** no permitted source found. The NBA's data leaves the ABA out. The four Wikipedia team seasons
looked at (Utah 1970-71, Kentucky 1971-72, New York and Denver 1975-76) have no game logs.

**Season averages:** Wikipedia (CC BY-SA) has some. The player categories of 30 club names used in the ABA
hold 1,516 pages, and 541 mention the league. A simple pattern finds an ABA season line from 1967-68 to 1975-76
for 214 people:

| Season starting | 1967 | 1968 | 1969 | 1970 | 1971 | 1972 | 1973 | 1974 | 1975 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| People with a line | 82 | 64 | 67 | 62 | 61 | 57 | 48 | 43 | 36 |

These are candidates from a pattern, not checked player-seasons. It can miss other table formats and can match a
line wrongly. A player with a detailed page is likely a better-known one (Inferred), so the lines are not a fair
sample of the league. They could support a table of known careers, not ratings of a whole league.

**Matching players across the leagues:** looks feasible. Wikidata lists an NBA player id for 151 of those 214,
and for all four test cases of the issue. None of these ids was compared with the NBA's own player list:

| Player | Wikidata | NBA id |
| --- | --- | --- |
| Julius Erving | Q209921 | 76681 |
| Rick Barry | Q434824 | 600013 |
| Artis Gilmore | Q965688 | 600014 |
| George Gervin | Q352110 | 76804 |

Those without an id may never have played in the NBA; that was not checked. The NBA's data has no ABA rows, so
an ABA table would need its own league key, as ADR-0077 says.

**Recommendation:** leave the ABA out until a permitted game-level source appears.

## 3. The Era-1 router (ADR-0077)

The router picks a rating model by which statistics a player's season recorded, instead of filling gaps
with averages. It is feasible:

- Its models can be trained now, on modern seasons with the unrecorded columns hidden. No old data is needed for that.
- The number of cases is small. New player statistics start in 1950-51 (rebounds), 1951-52 (minutes), 1970-71
  (starts), 1973-74 (steals, blocks, rebound split), 1977-78 (turnovers) and 1979-80 (threes): seven eras. Gaps within
  an era add some cases, and team turnovers start earlier than players'.
- It can be tested on modern seasons by hiding columns and comparing with ratings that use all of them. On the pinned
  rows of 1993-96 only the box-score features can be compared: no independent full ratings of those seasons are held for this.
- Whether a relation learned from modern play holds in 1950 cannot be tested by any data we have. The ratings of
  the earliest years would carry that caveat.
- With no old rows there is nothing to rate, so building it before section 1 is done gains nothing.

**Recommendation:** build it after the box scores arrive, and only if ratings of those years are wanted.

## 4. What was not checked

- No Kaggle file was opened. Its contents are described from its public page.
- The ABA counts come from one automated pass of 2026-12-25 and were not compared with the pages by hand.
  Three roster pages were left out by asking Wikidata which pages are about a person.
