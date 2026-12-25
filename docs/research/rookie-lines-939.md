# College and EuroLeague lines before the NBA: data and test (#939)

**Evidence:** links and tables **Original**, from public data. Test: `retrospective_exposed`, `prospective_claim: false`, **Experimental**, [written before scoring](rookie-lines-939-protocol.md).

## What was missing

**The issue's "0 rookies of 2026-27" is out of date.** 60 of the 66 players who debuted this season already had college lines in `pre-nba-674`. Its coverage table stops at 2025-26, which hid them.
The real gap was older: #674 has no line for any debut before 2015-16 and few before 2018-19.

| Debut season | Debuts | #674 | With new college lines | With EuroLeague too |
| --- | --- | --- | --- | --- |
| 2010-11 to 2014-15 | 386 | 0 | 232 | 277 |
| 2015-16 to 2017-18 | 281 | 78 | 213 | 238 |
| 2018-19 to 2025-26 | 836 | 670 | 706 | 735 |
| 2026-27 so far | 66 | 60 | 62 | 64 |

College box scores start in 2009-10, so earlier college careers cannot be found there. The two debutants left of 2026-27 have neither a college line nor a EuroLeague game before this season.

## College lines (`college-links-939-v1`)

A player is linked if his full name and the college in the league's player index both equal those of a line. 415 more players get 1,093 season lines.

**Check.** On the 813 players #674 had linked by ids, the rule finds 766. All 2,111 season lines that both have are the same, and none differ. Each player's own link was left out when the rule learned his
college's name. #674's ids were themselves matched by name upstream, so the two are not fully independent.

## Combine (`combine.parquet` in the same build)

| The 409 quarantined rows | Rows |
| --- | --- |
| No NBA player of that name, or of a similar one in those years | 370 |
| Linked now | 24 |
| A similar name, not linked | 8 |
| Only a namesake of another time played | 5 |
| A namesake whose height does not fit, or no measurement | 2 |

The quarantine was right for most of them. Three of the eight similar names are almost surely the same person: James (Jimmer) Fredette, Gregory (Greg) Smith and Josh Minnott (Minott). They stay
unlinked, because names are not guessed (#487). A player who changed his name could hide among the 370. Of the 24, 23 carried an id that is not the player's NBA id, such as Joe Ingles, Tiago Splitter and Larry Nance Jr. One of those ids, 199, belongs to another
Reggie Williams, who played from 1987. The rows are a separate table. #487's frozen table and the models that read it are unchanged.

## EuroLeague (`euroleague-939-v1`)

Plays of 5,038 games, 2007-08 to 2025-26, from an MIT-licensed GitHub repository at a fixed commit. No league site was asked.

- In every game the counted points equal the running score, and each shooter's points equal the league's running total. Rebounds, assists and the rest have no such check.
- Minutes add up to five players for both teams, within two minutes, in 4,922 games (97.7%). They are empty in the others, mostly of 2007-08.
- 138 NBA players are linked by full name to 6,059 games before their debut season. Two links were dropped because the player would have been in both leagues within three days, one because he was in college at
  the time, and one because two players share the name. There are no ids to check the links against.

**Other leagues.** The Australian league is on GitHub (`JaseZiv/nblr_data`, player box scores from 2015-16) but without a license. The maintainer approved private use on 2026-12-25 (ADR-0133). Matched on normalized full names, only 30 players have games there before their NBA debut, too few to test. No licensed copy of the Spanish or French league was found.

## Do the lines forecast rookies better?

Game Score per 36 minutes in the first season, 518 rookies of 2016-17 to 2025-26, each season forecast from the ones before. The weighted RMSE is 2.94 with the draft pick alone.

| Comparison | Change in RMSE, 95% interval |
| --- | --- |
| #674's college lines against the pick alone | **−0.203 [−0.333, −0.082]** |
| New college lines against #674's | +0.033 [−0.032, 0.094] |
| EuroLeague lines against all college lines | −0.021 [−0.054, 0.008] |
| The same, 41 rookies with a EuroLeague line | −0.206 [−0.410, 0.080] |

- College lines help rookies clearly. The older ones added here do not improve the forecast further.
- EuroLeague lines point the right way for the rookies who have them, but 41 are too few to be sure. By the rule neither source is shown to help, and no model changes.
