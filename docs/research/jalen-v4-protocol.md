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
