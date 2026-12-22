# Issue #793: multi-year, rookie, missed-game and playoff forecasts

- **Objective:** #793, under #790.
- **Branch:** `claude/issue-793-horizons`.
- **Done:** five forecast parts with walk-forward fits, one private input file and one runner. Report:
  `docs/research/m12-horizons.md`.
- **Decisions:** impact is scored on game margins with the real line-ups, so no estimate is scored against another estimate. One
  impact arm serves all horizons.
- **Review:** GPT-6.3 Astra (medium) found six blockers, all fixed and rerun: combine files dated a year late, ranges that used
  future exposure, eligibility that depended on today's lists, the wrong selection statistic, an unfair report comparison, and
  schedule lengths read from outcomes. Two selections changed (combine and report status are now chosen).
- **Focused re-review:** three leftovers (era effect credited to report status, guessed listings, schedule cap), fixed and rerun
  as run3. No selection changed. These last fixes have tests and checks but no further review.
- **Reported failures:** coverage of blocks, fouls and free-throw percentage; games-played ranges too wide; back-to-back risk
  still low; G League and box skills added nothing measurable.
- **Private outputs:** `bil-frontier-out/793/inputs-r3.pkl` and `793/run3`. Earlier runs are superseded.
- **Next:** #790 wrap-up.
