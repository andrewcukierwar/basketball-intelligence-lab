# v10 earlier in the day: protocol (#833)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Written before scoring. Nothing is chosen here.

**Question.** How much of v10's lead over the opening line comes from late injury news?

**Runs.** Frozen v10, refitted with injury reports published at least 24 hours, 6 hours, 2 hours and 30 minutes before tip. The
30-minute run must reproduce v10. Only the reports, and the projected minutes and absence columns built from them, change. A team with
no report by the cutoff falls back to its recent rotation, as in v10.

**Scores.** Margin RMSE on 2018-19 to 2022-23 and on 2023-24 to 2025-26. Against the stored opening and closing spreads, on the same
games. Intervals resample weeks, 10,000 draws, seed 535. Also the share of games where v10 picks the right side of the opening line, for all
games and for gaps of at least 2 and 4 points. Lines are read for scoring only (ADR-0084).

**Main comparison:** the 24-hour run against the opening line, on games where neither team played the day before.

**Known limits, set out in advance**

- The stored opening lines carry no posting time. Many are likely posted the day before or that morning (**Inferred**). The 24-hour run is
  the closest match, but not a proven one.
- With a back-to-back, the 24-hour run still uses last night's box score, which may be newer than 24 hours. The main comparison
  leaves those games out.
- One stored price is not proof that a bet could be placed at it, or for how much.
