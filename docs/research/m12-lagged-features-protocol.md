# Protocol: regressions on past misses, past gaps and context (#787)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Committed and reviewed before any arm was scored. Rules:
[contract](m12-market-aware-contract.md), ADR-0093. Already seen: the [#785](m12-implied-ratings.md) and
[#786](m12-bayes-corrections.md) results on every season. #786 found no gain from lines in the deciding seasons and small gains later, so a small
later gain here would not be news.

## Question

Can a regression find a use for v10's past gaps to the closing line that past results do not already cover, alone or in certain situations?

## Target and inputs

The target is v10's miss: final margin minus v10's sealed pregame margin. Every input is home minus away, except
that home court, travel and altitude describe the venue. All use games finished before 6:00 a.m.
Eastern on the game day, plus v10's own T−30 lineup and the schedule. No price for the game being forecast is an input.

Two histories per team, within the season: its past **misses**, and its past **gaps** (closing line minus v10). Each gives four features, pulled
toward zero while games are few: last 3, last 10, a lasting average (10-game half-life), and **fresh**, how far the last game sat from the
lasting average before it. A game with no line keeps its place in the gap history but adds nothing. Lasting against fresh is the split between a persistent disagreement and passing news.

| Context group | Meaning |
| --- | --- |
| Roster | share of minutes for players new to the team's last ten games; covers trades and signings |
| Role | share of minutes that moved between players against the last ten games |
| Coach | head coach started within 30 days |
| Lineup news | net points of tonight's known lineup change, and its size for each team; covers injuries |
| Schedule | rest, back-to-back, travel, altitude |
| Volatility | spread of the team's last ten misses |
| Season stage | fewer than 15 games so far |

Each group except schedule also interacts with both lasting averages. Uncertainty about tonight's lineup has no clean pregame measure here; the share
of minutes that moved and the size of the change stand in for it.

## Arms

| Arm | Inputs |
| --- | --- |
| `results` | past misses |
| `gaps` | past gaps |
| `both` | misses and gaps |
| `context` | `both` plus every context group |
| `trees` | the same inputs as `context`, in small boosted trees |

- The first four are ridge regressions. Inputs stay in natural units, so rare flags such as a new coach shrink hardest.
- Every arm refits weekly on earlier weeks and has six settings. The one with the smallest squared error on its own earlier forecasts is
  used. v10 stands alone until 200 games are in.
- With no lines, `both` equals `results`.

## Tests

On 2021-22 and 2022-23. A test passes if the 95% interval of the RMSE change is below zero and log loss is no worse, unrounded. Later seasons are
reported only.

1. **Main:** `both` minus `results`.
2. `both` minus v10.
3. `context` minus `both`.
4. `trees` minus `context`. The linear arms are the fixed baseline, so trees matter only if they beat it.

Four tests are run, so a lone pass on 2–4 is weak evidence.

Also reported: every arm against v10; `context` with each group, and with fresh, removed; fresh and lasting alone; the size and slope of corrections;
and overfitting, as the squared error saved in training against that saved on new games,
by period.

## Decision

All arms go to #788 as they are, with no retuning. Nothing here can change Pure, Frontier, v10 or the trial. One run; aggregates only.
