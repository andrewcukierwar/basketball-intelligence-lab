# Issue #793: multi-year, rookie, missed-game and playoff forecasts

- **Objective:** #793, under #790.
- **Branch:** `claude/issue-793-horizons`.
- **Done:** five forecast parts with walk-forward fits, one private input file and one runner. Report:
  `docs/research/m12-horizons.md`.
- **Decisions:** impact is scored on game margins with the real line-ups, so no estimate is scored against another estimate. One
  impact arm serves all horizons.
- **Reported failures:** coverage of blocks, fouls and free-throw percentage; games-played ranges too wide; back-to-back risk
  forecast too low; combine, G League and box rates added nothing measurable.
- **Private outputs:** `bil-frontier-out/793/inputs.pkl` and `793/run1`.
- **Next:** #790 wrap-up. A fresh test of the previous-game report input would need new data or a new protocol.
