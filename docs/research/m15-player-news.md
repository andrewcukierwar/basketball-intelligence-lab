# M15 · What was known about players before tip (#1002)

`bil.data.player_news` gives every source the same record. A **bulletin** is one source's whole statement about one team, one game and one kind of news: injury status, starting five, inactive list or minutes. It carries the source, its rank, the time it was published, the time this project saved it, the player ids, and the file's hash. A later bulletin replaces the earlier one completely, and a withdrawn one does not bring back the one before.

`known(...)` answers what could be used at a cutoff:

- Only bulletins **saved before the cutoff** count. A published time alone is not proof. It can be allowed for studies of old seasons, and the answer says so.
- **Missing, pending, empty, withdrawn and listed are different answers.** Only `empty` means that nobody is out. The live tip-off job treats a missing inactive list as an empty one. That file is pinned, so this is left for the maintainer.
- Each source counts with its newest bulletin. A source that takes its word back drops out unless nobody else speaks. Then the higher rank wins, then the later publication. Others that disagree are shown. Two different bulletins of equal rank and publication time are a conflict and name nobody.
- Two answers can be compared only if both are lists.
- A minutes cap needs a number that the source states. An inferred limit cannot carry one.

Nothing uses the module yet. It changes no forecast.

## The first three days

`scripts/m15_news_coverage.py 2026-12-25 2026-12-26 2026-12-27` read 155 saved injury reports and the signed tip-off receipts. 25 games, 50 team-games, regular season:

| News saved | By T−30 | By tip |
|---|---:|---:|
| Injury report | 49 (1 pending) | 49 (1 pending) |
| Confirmed five | 0 | 46 |
| Inactive list | 0 | 26 |

- The four missing fives are the first two games of December 25, before the source worked. All 23 later games had both fives (#932).
- Receipts carry the inactive list only since the reinstall of December 26, so 26 is not a rate of the source.
- After T−30 the reports changed five times, each from questionable to available. Nobody was newly ruled out.
- Of 125 officially inactive players, the T−30 report had listed 114 as out. It did not mention the other 11.
- Every printed name matched one player. An empty inactive list in a receipt would count as missing, because the job cannot tell the two apart. None occurred.

Three days are too few for a rate. No playoff games have been covered.

## Sources

| Source | Gives | When | May we use it? |
|---|---|---|---|
| NBA injury report (PDF) | Status, reason | Every 15 minutes, saved within minutes | In use, private research |
| NBA daily lineups file (stats.nba.com) | Confirmed five, inactive players | Median 18 minutes before tip | In use, approved by the maintainer (ADR-0138) |
| cdn.nba.com live box | Five, inactive players | Unknown | Refuses our honest client (403) |
| ESPN summaries | Status | No starter before any tip in 72 games | Not useful |
| X posts by teams and reporters | Late news, coach's words | Fast | Only through the paid API. Its [developer guidelines](https://docs.x.com/developer-guidelines) bar scraping and list AI/ML training as prohibited. Needs a decision on cost and terms |
| RotoWire and similar feeds | Expected fives, limits | Fast | RotoWire [is suing over scraping](https://www.rotowire.com/swish-lawsuit/). Needs a licence |

**No source in use states a minutes limit.** The official report gives a status and a reason only. So `minutes` bulletins have no source today, and a coach's words would need one of the last two rows.

Old seasons: official reports are held from 2021–22 and SportsDataverse copies from 2018–19, by published time only. Fives and inactive lists from old box scores were published after the game. They stay out of this record.
