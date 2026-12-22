# Plan for a prospective T−30 test of BIL Pure (#783)

**Status: proposal. Nothing here enrolls a game, installs a job or changes a frozen file.** The
window and enrollment need maintainer approval. **Original** design unless labelled.

**Recommendation:** use the full 2027-28 regular season as the test, and the rest of 2026-27 only
to rehearse delivery. A shorter window cannot answer the main question.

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

## Why not this season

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

## Before enrollment

| Step | Passes when |
| --- | --- |
| Own environment | the job runs from a locked environment that nothing else installs into (#724's cause) |
| Live inputs | every v10 input has a daily 2027-28 producer whose output matches an offline replay |
| Timed rehearsal | sealed between T−30 and T−25 on the busiest slate, with measured time and memory |
| New burn-in | one attempt over dates and games listed before it starts: at least 14 straight days and 100 games, at least 95% complete records |
| Failure drills | missing report, dead network, bad interpreter, timestamp outage and restore from backup |
| Independent review | a reviewer who did not write the code signs off on code, rules and freeze |
| Failed burn-in | reported in full and never trimmed to a passing stretch. A second attempt needs a fixed cause, new listed dates and maintainer approval |
| Maintainer approval | the window, candidate, controls and enrollment are approved in writing |

The biggest unknown is live inputs: v10 uses the SportsDataverse impact table, whose revision
history could not be audited (#766). If no dated daily copy can be captured, v10 cannot be enrolled
as is.

## Rules that hold throughout

- Games from 2021-22 to 2025-26, and any rehearsal game, earn no prospective credit.
- No change to the candidate, controls, rules or code during the window. A forced change ends the
  test and starts a new one.
- Research can continue alongside. New versions wait for the next window.

## Proposed dates

| Period | Use |
| --- | --- |
| January–March 2027 | build live producers and rehearse; no credit |
| Late 2026-27 season | burn-in, delivery only, on listed dates. The preseason has too few games for it |
| Summer 2027 | choose the candidate, review, freeze. A changed delivery path needs a new burn-in |
| 2027-28 preseason | delivery check of the frozen code; no credit |
| 2027-28 regular season | the test, first to last scheduled day, if approved |
