# Protocol for the prospective tests of BIL Pure (#783)

**Status: proposal, awaiting maintainer approval of the window below.** Merging it approves the design and the window rule. It
enrolls no game, installs no job, and changes no frozen file or live process. **Original** design unless labelled.

Two separate tests share a season and nothing else:

1. **T−30 cohort:** does v10 beat Ten + Return and the ten-model average 30 minutes before tip?
2. **Early cohort:** does v10's forecast from the evening before hold information that the betting line only picks up later?

**Recommendation:** use the full 2027-28 regular season for both, and the rest of 2026-27 only to build and rehearse.

## Window spec

| Item | T−30 cohort | Early cohort |
| --- | --- | --- |
| First day | first regular-season game date on the league's 2027-28 schedule | same |
| Last day | last regular-season game date on that schedule | same |
| Games | every regular-season game; about 1,230 | those where neither team plays the day before; about 850 |
| Forecast sealed | T−30 to T−25 | 20:30 to 20:45 ET the evening before |
| Looks at results | one, after the last day | one, after the last day **and** after the T−30 outcome is sealed |
| Enrolled now | no | no |

- The two dates and the schedule's SHA-256 are written into the freeze at least 7 days before the first game, then never move. The schedule is not
  published yet, so this approves the rule that sets the dates. Play-in, playoff, preseason and All-Star games are out. So is any game
  the league does not count as regular season.
- If a cohort's burn-in has not passed by the first day, that cohort does not start. The other may.

**Windows considered**

| Window | Games, T−30 | Smallest gain over Ten + Return it can detect | Games, early | Verdict |
| --- | ---: | ---: | ---: | --- |
| February 1 to April 11, 2027 | 489 | 0.33 | about 340 | too few, and no live producer exists yet |
| **Full 2027-28 season** | 1,230 | 0.21 | about 850 | **recommended** |
| 2027-28 and 2028-29 | 2,460 | 0.15 | about 1,700 | enough to detect v10's 0.187 gain, a year later |

# T−30 cohort

## What is tested

| Role | Forecast |
| --- | --- |
| Candidate | xRAPM v10, code `3236c12`, unless a successor is approved and frozen before enrollment |
| Main control | Ten + Return, the ten-model average with injury-aware minutes (ADR-0088) |
| Second control | the original ten-model average |
| Diagnostic only | T−30 market line and closing line |

One candidate enters. If #781 or a later study produces a better one, it replaces v10 before the
freeze or waits for the next window.

## How many games are needed

Computed from v10's 3,680 sealed stress forecasts, with errors grouped by week. **Experimental**;
the effects come from seasons already seen and are likely to be too large. Smallest effect is the
true RMSE gain detected 80% of the time with a two-sided 95% interval.

| Control | v10's gain on stress | Games to detect that gain | Smallest effect, 600 games | Smallest effect, 1,230 games |
| --- | ---: | ---: | ---: | ---: |
| Ten + Return | 0.187 | 1,487 | 0.295 | 0.206 |
| Ten | 0.390 | 628 | 0.399 | 0.279 |

- A full season detects a true 0.187 gain over Ten + Return about 72% of the time.
- If the real gain is half of what stress showed, one season will usually be inconclusive.
- Small steps between v10 and a close relative cannot be confirmed this way. A 0.02 gain would need
  several seasons.

## Why the T−30 test is not this season

- #704's burn-in failed: 0 of 28 games were sealed on December 16–18, so at most 86 of 114 can ever
  count against a 95% gate (#724). That result stands and is not waived.
- #680's window, January 1 to April 11, belongs to its own registered trial. BIL Pure does not join
  it, borrow its games or change its rules.
- #544's minutes experiment and #44's shadow run keep their own clocks, games and receipts.
- The signed schedule has 489 regular-season games from February 1. A new burn-in would use some of
  those first.

## Clocks and evidence

| Step | Deadline | Evidence kept |
| --- | --- | --- |
| Injury report | published by T−30 | raw file, its hash, the time we received it, and its printed time |
| Ratings and minutes | games finished before the week's first game day, plus any dated input v10 already reads later in the week | input hashes and latest game used |
| Forecast | sealed by T−25 | margin, probability, code, model and input hashes |
| Timestamp | receipt dated by T−20 and before the actual tip | RFC 3161 receipt from an outside authority |
| Tip time | after the game | scheduled tip at sealing and actual tip |
| Outcome | after the game, by separate code | final score and its source |

- **Received time decides eligibility, not printed time.** The stress score assumed instant delivery:
  in most games the chosen report is stamped exactly T−30 (#766). A live report that arrives after
  the origin is not used, and the previous one stands.
- A forecast counts only if its receipt verifies and its game, origin and hashes match the schedule.
- **The outside receipt proves the time, not the local clock.** A forecast whose receipt is missing, or
  dated after T−20 or at or after the actual tip, is late, whatever its own seal says. A later receipt never repairs it.
- The candidate and both controls use the same report and are sealed together in one record, with one
  receipt. A record missing any of the three is incomplete and does not count for any of them.
- T is the tip time the league listed when the forecast was sealed. If the tip then moves within the same Eastern
  date, the sealed forecast stands and the game is flagged. A move to another date is a postponement.

## Denominator

- Pin the full schedule, with its hash and receipt, before the first game.
- The denominator is every regular-season game on that schedule, plus regular-season games the league
  adds later. It includes late, missing and failed forecasts. No game is removed because of its result.
- A game never played by the window's last day leaves the denominator only if the league cancelled it
  or moved it past that day. Each one is listed with the league's notice.
- The window's first and last days are dates written in the freeze. They do not move. If the burn-in has
  not passed by the first day, this test does not start, and a new window needs new approval.
- Report by week: scheduled, sealed on time, late, missing, fallback used, receipt failed, graded.
- A postponed game counts once, on the date it is played inside the window, with a new forecast at its
  new T−30. An earlier sealed forecast for the old date is kept and not scored.
- Fallbacks are listed before the freeze. A fallback forecast is still a graded forecast.

## Decision rule

One look, after the last game in the window. Before it, only delivery counts are read, never scores.

1. **Coverage:** at least 95% of the denominator has a complete record: candidate and both controls,
   sealed on time, receipt verified, outcome graded. Below that the result is "no claim".
   Every comparison below uses exactly those games and no others.
2. **Gain:** against each control, margin RMSE lower by at least 0.05, with the paired weekly 95%
   interval entirely below zero (10,000 draws, seed 535). The candidate must pass both.
3. **Safeguards:** log loss no worse than either control by more than 0.001, the candidate's average
   margin bias within 1 point, its home-win bias within 0.02.
4. **Result,** first line that applies:
   - "no claim" if coverage fails;
   - "worse" if the RMSE interval against either control lies entirely above zero;
   - "confirmed" if every gain and safeguard check passes against both controls;
   - "inconclusive" otherwise, including a gain on RMSE that fails a safeguard.

A sensitivity check, which cannot change the result, repeats the comparison as the average
difference in squared error per game over the whole denominator, counting zero for every game that lacks a complete
record.

## Market diagnostics

- Capture the T−30 quote on its own clock, with source and received time. Store it where the
  forecasting code cannot read it.
- Open market data only after the decision above is sealed.
- Report the gap to the T−30 line and to the close separately, on games that have each quote.
- A missing T−30 quote stays missing. The close never stands in for it.
- Report how many quotes are missing or stale, and how many games had injury news between T−30 and
  tip. That is where the close has information the forecast could not have.

# Early cohort

**Question.** #833 found that v10, with only day-before injury reports, did better than stored opening lines. Those lines have no posting times,
so nobody can say which came first. This test records both clocks.

**Evaluation only.** ADR-0084 stays in force. No line is an input, a tuning target or a reason to change a model.

## What is recorded

| Step | Rule | Evidence kept |
| --- | --- | --- |
| Forecast | sealed 20:30 to 20:45 ET the evening before, from data received by 20:30 | margin, probability, code, model and input hashes |
| Outside timestamp | receipt dated by 21:00 ET | RFC 3161 receipt |
| First line seen | every poll from two days before the game, 10 minutes apart | raw response, its hash, request and received times, the server's own date and cache headers, book, spread and price |
| **Paired line** | the first valid line from a poll **requested after** the forecast's outside timestamp and received by 10:00 ET on game day | same |
| Closing line | the valid line from the last poll received before the actual tip, no more than 15 minutes before it | same |

- **Why the paired line comes after the forecast.** It is a line that still stood once the forecast existed. Comparing with an older
  opening line would give the forecast a head start.
- **A valid line** comes from a successful response whose server date is after the forecast's outside timestamp and within 2 minutes of our clock, and whose
  cache age, if given, is under 2 minutes. Anything older, undated or failed is not a line, and the next poll is tried.
- **The order must be** forecast timestamp, then paired poll, then closing poll, then actual tip. The paired and closing lines must come from different polls.
  If either is missing by its deadline, the game has no pair. It stays in the denominator and nothing is filled in.
- A feed can repeat an old price under a new date. The log cannot rule that out, so unchanged lines are reported as a count.
- The first line seen is logged for every game and reported. It counts as the opening line only if the poll before it succeeded and showed no line.
  It is also the paired line if it is valid, first appears after the timestamp and arrives by 10:00 ET.
- 20:30 ET is chosen because teams not playing that day must report injuries by 17:00 local time (**Inferred** from league rules; to be
  confirmed in rehearsal), which is 20:00 ET on the west coast.
- One named book for the whole window, fixed in the freeze, from the ESPN feed ADR-0051 already authorises for private evaluation. No averaging, and
  no switching books when one is missing.
- v10's evening forecast uses only games final and received by 20:30. It is a different forecast from the T−30 one and is labelled so.

## Isolation

- Its own job, folder, environment, timestamps, denominator and result file. The T−30 job cannot read any of them.
- Lines go to an evaluation-only store that no forecasting code may import, guarded by the existing lineage tests.
- Neither cohort can borrow the other's games, repair its gaps or change its rules. One failing does not affect the other.
- **No early look.** Line values, movements and scores stay unread until the window's last day has passed **and** the T−30 cohort's outcome is sealed. Before then only
  delivery counts may be read: whether a line arrived, not its value.
- If the T−30 cohort never starts or ends early, a signed record saying so counts as its outcome. The early cohort still waits for the last day.
- #784's Market-Aware contract covers closing lines of finished games only. These logs are not a source for it.

## Which games count

- **The game date** is the Eastern date of the listed tip. A game qualifies if neither team has a game listed on the Eastern date before it.
- **Qualifying is fixed at 20:30 ET the evening before,** from the schedule received by then. The denominator is every game that qualifies at that moment,
  whether or not a forecast, timestamp or line follows.
- A later change cannot remove a game or add one, with two exceptions. A game moved to another date or cancelled at any time after 20:30 leaves, sealed or not, and is
  listed with the league's notice. A moved game enters again if it qualifies at 20:30 the evening before its new date. Any earlier forecast for it is kept and not scored.
- A game added or moved so late that its 20:30 has passed never qualifies. It is listed, not counted as a miss.
- A tip moved within the same date changes nothing except the closing line, which follows the actual tip.

## Decision rule

**Main measure.** Write every line as the home team's expected margin, so a home spread of −3 is +3. For each game with a complete pair:

`move = sign(forecast − paired) × (closing − paired)`

If v10 says +6, the line says +3 and it closes at +4, the move is +1. Moving past the forecast counts in full. A game where the forecast equals the paired
line has no side: it counts toward coverage, is left out of the average, and is listed. Each remaining game has equal weight.

1. **Coverage:** at least 95% of the denominator has a sealed, timestamped forecast, and at least 90% has that plus a complete pair. Otherwise, or if no game
   can be scored, the result is "no claim".
2. **"Confirmed"** if the 95% interval of the average move is entirely above zero.
3. **"Worse"** if it is entirely below zero. **"Inconclusive"** otherwise.

**Interval:** draw whole Monday-to-Sunday Eastern weeks with replacement, as many as the window has, and average the games drawn. Repeat 10,000 times with
seed 535, and take the 2.5th and 97.5th percentiles.

**Reported, never deciding:** the same on games 2 or more points apart; margin RMSE against the paired line; how often the forecast picks the right
side; the first line seen; games with injury news after the seal.

**What a pass would and would not mean.** It would show that the early forecast holds information the market later adopts. It would **not** show
profit: that also depends on the price, on betting limits, and on the line still being there.

## Why this measure

**Experimental, and found after seeing #833's results,** on 5,367 rested games with stored opening and closing lines. Intervals are 95%, by week.

| Stored games | Move toward v10's 24-hour forecast | Same, 2+ points apart |
| --- | --- | --- |
| 2018-19 to 2022-23 | +0.46 [+0.39, +0.54] | +0.84 [+0.72, +0.97] |
| 2023-24 to 2025-26 | +0.66 [+0.55, +0.76] | +1.14 [+0.93, +1.34] |

It is above zero in each of the seven seasons that has opening lines, from +0.21 to +0.76.

| Test | Games needed |
| --- | ---: |
| Margin RMSE against the line, to confirm the 0.095 gain seen in #833 | about 6,900, or eight seasons |
| Line movement, if the true effect is half the later-season one | about 340 |
| Line movement, if it is half the earlier one | about 770 |

- With 850 **scored** games, the rule should confirm a true average move of 0.22 points about 80% of the time. At the lowest coverage allowed, 765 pairs, that
  becomes 0.23, and games with no side raise it slightly. These are normal approximations from past data, not measured rates. The three sample sizes above are for the same 80%.
- There is no minimum size beyond the interval. An earlier draft asked for 0.20 points as well, which would have cut that 80% to about 60%.
- **This corrects #833,** which said 300 games of margins would settle the question. They would not.
- The stored result could still be an artefact: if those openers were posted before v10's inputs existed, any later forecast would look
  prescient. That is exactly what the timed test checks.

# Both cohorts

## Before enrollment

| Step | Passes when |
| --- | --- |
| Own environment | the job runs from a locked environment that nothing else installs into (#724's cause) |
| Live inputs | every v10 input has a daily 2027-28 producer whose output matches an offline replay |
| Timed rehearsal (T−30 cohort only) | sealed between T−30 and T−25 on the busiest slate, with measured time and memory |
| Early rehearsal (early cohort only) | 14 days of logging the chosen book: when lines first appear, how often a paired and a closing line exist, and whether a price is given. If fewer than 90% of games would qualify, the clock or book is changed before the burn-in, looking at availability only |
| New burn-in, one per cohort | one attempt over dates and games listed before it starts: at least 14 straight days and 100 games (60 for the early cohort), meeting that cohort's coverage rule |
| After the burn-in | the candidate, book, clocks and delivery code stay as they were. Changing any of them means a new burn-in for that cohort |
| Failure drills | missing report, dead network, bad interpreter, timestamp outage and restore from backup |
| Independent review | a reviewer who did not write the code signs off on code, rules and freeze |
| Failed burn-in | reported in full and never trimmed to a passing stretch. A second attempt needs a fixed cause, new listed dates and maintainer approval |
| Maintainer approval | the window, candidate, controls and enrollment are approved in writing |

The biggest unknown is live inputs: v10 uses the SportsDataverse impact table, whose revision
history could not be audited (#766). If no dated daily copy can be captured, v10 cannot be enrolled
as is.

## Rules that hold throughout

- Games from 2021-22 to 2025-26, and any rehearsal game, earn no prospective credit.
- No change to the candidate, controls, rules or code during the window. A forced change ends that
  cohort's test and starts a new one.
- Research can continue alongside. New versions wait for the next window.

## Proposed dates

| Period | Use |
| --- | --- |
| January–March 2027 | build live producers and rehearse; no credit. Line logging rehearses January 1–14 as its own job, installed by December 29 (approved December 22, 2026) |
| Late 2026-27 season | burn-in, delivery only, on listed dates. The preseason has too few games for it |
| Summer 2027 | choose the candidate, review, freeze. A changed candidate or delivery path needs a new burn-in |
| 2027-28 preseason | delivery check of the frozen code; no credit |
| 2027-28 regular season | the test, first to last scheduled day, if approved |

## What approval covers

| Merging this approves | It does not approve |
| --- | --- |
| both cohorts' rules and the window rule | enrolling any game |
| 2027-28 as the target season | installing or changing any live job, including line logging |
| ESPN lines as the early cohort's evaluation-only source | using any line as a model input, or changing ADR-0084 |

Installing the logger, passing the burn-ins and the final freeze each need their own written approval.
The logger is built but not installed: [m12-line-logger.md](m12-line-logger.md) (#856).

Sample sizes come from `python -m bil.evaluation.m12_early_power --shared <shared.pkl> --early <#833 output> --lines <#671 lines.parquet>` (early cohort) and the 3,680 sealed v10 forecasts (T−30).
