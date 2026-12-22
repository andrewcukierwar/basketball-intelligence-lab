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
| Ratings and minutes | games finished before the day | input hashes and latest game used |
| Forecast | sealed by T−25 | margin, probability, code, model and input hashes |
| Timestamp | within 24 hours of sealing | RFC 3161 receipt from an outside authority |
| Tip time | after the game | scheduled tip at sealing and actual tip |
| Outcome | after the game, by separate code | final score and its source |

- **Received time decides eligibility, not printed time.** The stress score assumed instant delivery:
  in most games the chosen report is stamped exactly T−30 (#766). A live report that arrives after
  the origin is not used, and the previous one stands.
- A forecast counts only if its receipt verifies and its game, origin and hashes match the schedule.
- The candidate and both controls use the same report and are sealed together.
- If a tip moves after sealing, the sealed forecast stands and the game is flagged.

## Denominator

- Pin the full schedule, with its hash and receipt, before the first game.
- Every scheduled regular-season game stays in the count, including late, missing and failed
  forecasts. No game is removed because of its result.
- Report by week: scheduled, sealed on time, late, missing, fallback used, receipt failed, graded.
- Postponed games follow one rule fixed at the freeze: they count if played inside the window.
- Fallbacks are listed before the freeze. A fallback forecast is still a graded forecast.

## Decision rule

One look, after the last game in the window. Before it, only delivery counts are read, never scores.

1. **Coverage:** at least 95% of scheduled games sealed on time and graded for the candidate and
   both controls. Below that the result is "no claim".
2. **Gain:** against each control, margin RMSE lower by at least 0.05, with the paired weekly 95%
   interval entirely below zero (10,000 draws, seed 535). The candidate must pass both.
3. **Safeguards:** log loss no worse by more than 0.001, average margin bias within 1 point, home-win
   bias within 0.02.
4. **Otherwise:** "inconclusive" unless an interval lies entirely above zero, which is "worse".

Missed games are also shown under a sensitivity check that scores each with Ten + Return's forecast
for both sides, so gaps cannot look like a gain.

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
| New burn-in | at least 95% on time with verified receipts over at least 14 straight days and 100 games |
| Failure drills | missing report, dead network, bad interpreter, timestamp outage and restore from backup |
| Independent review | a reviewer who did not write the code signs off on code, rules and freeze |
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
| January–April 2027 | build live producers and rehearse; no credit |
| Summer 2027 | choose the candidate, review, freeze |
| 2027-28 preseason | burn-in, delivery only; if it has fewer than 100 games, the test starts later |
| 2027-28 regular season | the test, if approved |
