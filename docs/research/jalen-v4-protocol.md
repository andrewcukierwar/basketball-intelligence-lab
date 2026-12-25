# JALEN v4 protocol: four factors (#916)

**Date** 2026-12-24 · **Evidence class** Original design, Experimental · replaces the version of earlier the same day, which was never scored on 2025-26 or 2026-27

## What is fixed

- **Ratings do not change.** v4 splits a rating that already exists into shooting, turnovers, rebounding and free throws, with the constants in `bil.models.four_factors`.
- **Readable forecast**, research only: a linear fit without intercept on home court (0 at neutral sites), v2's projected rating gap with team term, home back-to-back, away back-to-back and a no-fans term (home games of 2020-21 and of the 2020 restart). It is refitted weekly on all earlier games since 2018-19, with equal weights.

## Scoring

- The split has no forecast to score. Its checks are that it adds up, and that each factor predicts its own outcomes.
- The readable forecast is scored once on 2026-27 through December 23, as a replay at T-30, against v1 and v2 on the same games, with week-bootstrap intervals.
- No constant changes in response to 2025-26 or 2026-27 results. A change makes a new candidate.
- Outside ratings and closing lines are yardsticks only.

## Score, added after the protocol was committed (4bb442bc)

**Correction (#975, 2026-12-25).** The 2026–27 replay below is superseded: the last 15 margins were placeholders. [Corrected finals and M15 replay](pressure-974.md#correction-to-the-previous-shadow-results). On the original night, v1 scored 14.227, v2 14.195, v3 14.218 and the readable model 14.152. The original figures are retained for audit.

451 games, October 20 to December 23, 2026, replayed at T-30:

| Forecast | RMSE | Readable forecast minus it |
| --- | ---: | --- |
| Readable forecast | 13.942 | |
| JALEN v2 | 13.956 | -0.014 [-0.116, +0.096] |
| JALEN v1 (live) | 13.991 | -0.049 [-0.134, +0.050] |

All three are level within noise. These are replays, not forecasts saved before tip-off.
