# Do teams that own their pick lose more in the spring? Protocol (#939)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Written before scoring.

**Question.** #913 found that v10 is worst from April on, with a home bias. Does it help to know which teams are out of the race and whether losing
improves their own draft pick?

**Pick ledger.** Wikipedia's page for each draft from 2005 to 2026 says for each first-round pick which team it came from, with dated notes on the trades. A
team's own pick is **gone** if another team made it and the first dated trade, if one is given, was before March 1 of that season. Otherwise it is **own**.
A pick that was owed but kept through its protection counts as own, because losing still helps. The ledger lists such cases where a page names them.

**Out of the race.** On the morning of a game from March 1 on, from finished games only: the team is behind the last qualifying place of its conference (8th; 10th
from 2020-21) by at least three games and by at least a third of its games left.

**Model.** Home margin minus the forecast = `a` × (home out and own − away out and own) + `b` × (home out and gone − away out and gone). If owning the pick
matters, `a` is below `b`.

| Seasons | Forecast | Use |
| --- | --- | --- |
| 2004-05 to 2017-18 | A margin Elo made for this test, tuned on 1996-97 to 2003-04 | Estimates `a` and `b` |
| 2018-19 to 2022-23 | v10 at 30 minutes | Judges them |
| 2023-24 to 2025-26 | v10 at 30 minutes | Reported once |

**Arms**, added to v10 with the earlier estimates: `out` (one coefficient for both), `ledger` (`a` and `b`), and `refit` (`a` and `b` estimated on v10's own errors in
earlier seasons as well, one season at a time).

**Rule.** RMSE over March and April games, resampling team-pairs' weeks 10,000 times, seed 535. An arm is adopted if its 99% interval against v10 is below zero in the
judging seasons and the change keeps its sign later. The ledger itself is worth using only if `ledger` beats `out`. With #937's list, 48 changes have been
tried on v10's margins; these make 51. Closing lines are not read.

## Added after the first scoring

- **2025-26 was missing** from the first run, because the mirror's line scores are empty there. Results now come from the box scores for every season.
- **A fourth arm, `settled`, was found by looking.** In 2004-05 to 2017-18, teams whose playoff seed could no longer change lost by about five points more than expected.
  A seed is settled when no team of the conference can pass or be passed, by wins and games left, and the team is not out of the race. The arm adds one coefficient,
  estimated on those seasons only, to v10. The same rule decides, and 52 changes have now been tried. It was found after v10's errors in the judging seasons had been
  seen for this group, so it needs a prospective check before use.
- **An independent review found four departures from this protocol, now corrected and scored again:** games of May 2021 were included; whole calendar weeks were resampled; the games left came from the season
  as it was played, so the stop of March 2020 was known in advance; and trades told in notes further down the page counted as undated. No conclusion changed.

## Added on 2026-12-25: protections (written before scoring)

The draft pages do not tell which picks were protected. Wikipedia's lists of each season's transactions (2004-05 to 2026-27, CC BY-SA 4.0) do: every trade has its day and its picks, protected ones are marked, and from 2019-20 on
notes give the range. `pick_protections_939` reads every traded first-round pick from them.

**A pick is protected** for the spring of a draft year if, before March 1, a list shows its team trading it with a protection for that year, or with one that rolls over to that year and the team still had its pick the year before. If the
draft ledger has the pick with its own team, or shows no trade before March 1, only a trade in a list counts.

**One new arm, `protections`.** As `ledger`, but a protected pick counts as owned whether or not it changed hands in the end, because on March 1 losing could still keep it. Same seasons, same rule, and it must also beat `ledger`. It makes 53
changes tried on v10's margins. **Expected limits:** few teams are both out of the race and have a protected pick, and before 2009 hardly any protection is marked.
