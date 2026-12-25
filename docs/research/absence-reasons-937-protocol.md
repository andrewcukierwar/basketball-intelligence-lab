# Why a player was absent, and how badly he is hurt: protocol (#937)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Written before any arm was scored.

**Question.** Do absence reasons, injury severity, or a separate availability model improve projected minutes and game margins?

**Base.** #835's `trees`: LightGBM on v10's Return-EB minutes, recent minutes, report status and schedule. It is fitted again each
month on finished games. v10's own minutes (`base`) are the second reference. Reports stop 30 minutes or 24 hours before tip.

**New inputs**

| Group | Inputs | Source |
| --- | --- | --- |
| `severity` | ADR-0094 tier of the player's row on the report that the base already reads, seven flags | `injury-unified-v1` |
| `reasons` | previous team game: coach's decision, injured, inactive, or absent for another reason or unlisted; counts of the first three over ten games; length of his latest injured or inactive run; games played since that run; first game back | box score comments and inactive lists |

A reason comes only from the team's **earlier** games, never from the game being forecast. At 24 hours, a game the night before is left out of
the new inputs. (The base still sees it; #833 records that limit.)

**Arms**, at each cutoff, with #835's learner settings:

| Arm | Minutes |
| --- | --- |
| `severity` | `trees` with the severity flags |
| `reasons` | `trees` with the reason inputs |
| `both` | `trees` with both |
| `split_short` | Model A × Model B, with B trained from 2018-19 |
| `split_long` | the same, with B trained from 2013-14 |

- **Model A** is `P(plays | report)`: a LightGBM classifier on the inputs of `both`, trained only on games with v10 minutes, 2018-19 onward.
- **Model B** is `E[minutes | plays, who else is active]`. Its rows are the players who did play. Its inputs are his recent minutes, his minutes
  when he played, games played of the last ten, days since his last game, schedule, and the usual minutes of teammates who did not play. It
  never sees a report and never says whether anyone plays, so real absences in its training rows cannot leak into A. In a forecast,
  A's probabilities give the expected missing minutes.

Everyone ruled out gets zero, and each team is scaled to 240 as in #835.

**Rule.** Seasons 2018-19 to 2022-23 choose; 2023-24 to 2025-26 are then reported once.

- **Minutes:** mean absolute error over every projected player, against `trees`. Weeks are resampled 10,000 times, seed 535. With ten
  arms, an arm passes if the upper end of its one-sided 99.9% interval is below zero.
- **Margins:** RMSE, with v10's head refitted as in #835. An arm could replace v10's minutes only if its 99% interval against
  `base` is below zero.
- Also reported: log loss of A with and without the new inputs, and the error of B on players who played, short against long training.

These add ten arms to the 38 changes already tried on v10. All seasons have been seen before in this project. No 2026-27 game is read.
