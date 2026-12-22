# Protocol: market-implied ratings and the disagreement monitor (#785)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Committed and reviewed before any closing spread was
read for this study. Already seen: v10's and the closing line's accuracy on every scored season. Rules:
[contract](m12-market-aware-contract.md), ADR-0093.

## Question

Do closing spreads of **earlier** games rate the 30 teams better than earlier results do? And when BIL Pure (v10) and the market disagree
about a team, does the disagreement last, and who is closer?

## Inputs

| Input | Source | Check |
| --- | --- | --- |
| Closing spreads | the one approved file, copied to the Market-Aware store | SHA-256 `b58911bf…`, only the spread and quote time are read |
| Games, clocks, schedule context, lineup news, forecasts | `bil.evaluation.m12_pure_export`, which reads no market data | SHA-256 `4b6640cb…` |
| Sealed v10 forecasts, 6,140 games | the same export | SHA-256 `e74a21e5…`, registered in the contract |

**Start times audited, as the contract asked.** Listed start times are not real tip-offs: the median game tips 11 minutes later, and 85% of
quotes are timed after the listed start. The study uses the first first-period clock in the archived play-by-play instead, and requires
both a period-start and a game-end event. Against that clock about
28 quotes in six seasons were taken after tip-off, and the contract rejects them. The rule itself is unchanged. Clocks were compared without
reading a price.

Lines join by the date played and the teams, so a quote for a postponed event finds no game. Event clocks over 8 hours after tip are
corrections made later and are ignored (14 games).

## Ratings

One filter, run twice: `market` learns from closing spreads and `results` from final margins.

- **A game is worth** home rating minus away rating, plus home court, rest, back-to-back, travel, altitude and lineup news.
- **Lineup news** is the change in a team's strength from its T−30 expected minutes against its last ten games, at the same day's
  ratings. It keeps a known absence from being read as a change in talent.
- **Movement:** ratings drift daily, drift more when new players take minutes (even in a game with no line), and keep 60% into the next
  season.
- **What can be known:** only differences between teams. The ratings are held to a zero sum, and each has a standard deviation.
- **Settings** (drift, new-player drift, one-game noise) are picked on 2020-21 only, by how well each filter predicts its own next
  observation. 2020-21 is not scored and its forecasts are not
  saved. All other constants are fixed in the code.

Each forecast day refreshes at 6:00 a.m. Eastern and learns from games finished before then. The forecast uses that day's T−30 lineup news,
as v10 does. No price for the game being forecast is an input.

## Comparisons

All arms are scored on the same 6,140 games: `market`, `results`, v10, and #781's `frontier`, `enhanced` and `combined`.

- **Main test:** `market` minus `results` margin RMSE on 2021-22 and 2022-23, with a 95% interval from resampling weeks (10,000 draws).
  Below zero means lines rate teams better than results do. Later seasons are reported only.
- **Also reported:** MAE, log loss, each arm against v10, and how often the next line falls inside the filter's stated 80% and 95% ranges.
- `market` learns from the market, so matching the market is not evidence of skill.

## Monitor

Windows count games that have both a v10 forecast and a usable line; the few without one are skipped, so "next game" means the next such
game. For each team and date: average gap (v10 minus market), direction, share of games in the same direction, average misses and which was closer,
over the last 1, 3, 5 and 10 games, the season, and with a 10-game half-life.

Each game's gap splits exactly in two:

- **Standing:** v10 minus the margin implied by earlier lines.
- **News:** that implied margin minus the actual line. It holds late scratches, matchups and noise.

Reported: how well each window describes the team's next gap, how often both miss by 10 or more the same way, how often v10 is closer by size of gap,
and every team-season's average. The Pelicans are shown beside their rank among all 30 teams, with no assumption that they were
mispriced.

## Decision

Nothing here can change Pure, Frontier, v10 or the trial.

- If the main test's interval is below zero, implied ratings go to #786–#788 as an information source. Otherwise they still go forward as
  a labelled arm, because #788 needs all eight, but with this result attached.
- Whether a gap predicts v10's **next miss** is not tested here. That belongs to #786 and #787.

The run stops if any season has usable lines for under 95% of games, if spreads look mis-signed, or if daily and whole-history line
checks disagree. One run. Rows stay private; only aggregates are published.
