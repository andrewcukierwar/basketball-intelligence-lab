# Learned minutes correction for v10: protocol (#835)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Written before any arm was scored.

**Why.** v10 gives every player missing from the injury report a full chance to play. With no report it repeats the recent rotation.
#793 showed that absences can be partly forecast. #833 showed that day-before forecasts lose 0.157 RMSE on later seasons to late news.

**Base.** Frozen v10 with reports cut off 24 hours before tip (#833), and v10 itself at 30 minutes.

**Correction.** One row for each player v10 gives minutes to. The target is his real minutes, scaled so each team sums to 240, and zero if
he did not play. Inputs, all known at the cutoff:

- v10's projected minutes and his rank in the team;
- his minutes over the team's last game, last three and last ten; games missed in the last ten, the current run of missed games, and
  days since he last played;
- his report status now, whether his team has a report at all, and his status before the team's previous game;
- back-to-back, games in the last four days, the team's game number, and how many of the team's projected minutes belong to players
  listed as uncertain.

Forecasts are clipped at zero, set to zero for players ruled out, and scaled to 240 with nobody above 48. Models are refitted at the start
of each month on all earlier games since 2018-19, once 600 team-games exist. Until then v10's own minutes stand.

| Arm | Learner |
| --- | --- |
| `linear` | ridge on the inputs and their products with v10's minutes, standardised, penalty 100 |
| `trees` | LightGBM, 200 rounds, learning rate 0.05, 15 leaves, at least 200 rows a leaf, 70% of columns and rows, mean of three seeds |

Two learners at two cutoffs make four arms. Settings are fixed in advance. The new minutes replace v10's in every rating sum. The ratings,
the absence columns and the head stay v10's; the head is refitted as usual.

**Rule.** Judge each cutoff alone, on margin RMSE over 2018-19 to 2022-23. An arm passes if its 99% interval against that cutoff's base is
below zero, resampling weeks, 10,000 draws, seed 535. If both pass, take the lower error. With #831's 26 arms and the eight BIL Pure changes, these make 38
changes tried on v10.

Then report 2023-24 to 2025-26 once, with minutes error for all seasons and the 24-hour run against the stored opening line on rested games
(scoring only, ADR-0084). #833's limits on the 24-hour clock apply here too.

## Change after review

The first run left one of v10's inputs on the old minutes: #684's rating sums, which set the scale of the consensus. The rerun rebuilds them
for each arm, as the protocol says. No decision changed.
