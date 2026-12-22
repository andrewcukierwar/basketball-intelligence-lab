# Issue #794: Actual impact, game attribution and win probability added

- **Objective:** #794, under #790.
- **Branch:** `claude/issue-794-actual-impact`.
- **Done:** season raw, luck-adjusted and luck impact on #551's fit; event-by-event points and win probability credit;
  import barrier test. Report: `docs/research/m12-actual.md`.
- **Decisions:** #551's ridge, prior and record types kept. Shot rates come from the previous season. Time passing, the
  pregame edge and period boundaries are shown as buckets, not spread over players.
- **Checks:** all exact identities hold. Reported misses: unallocated points of 1.02 in 2021-22 and 1.002 in 2024-25 (limit 1), and
  luck-adjusted beating raw out of sample in only six of ten seasons.
- **Review:** GPT-6.3 Astra (medium) found six blockers, all fixed: guessed free-throw types, technicals charged to earlier
  offenders, win probability above 1 on three-shot trips, a split-half check that was not held out, dropped priors, and
  output names the forecast guard accepted. A focused re-review found two leftovers (kept-ball trips, the `teams`
  column), also fixed and tested.
- **Discovery:** 2025-26 is built from the V3 feed, with labels in words and heaves missing from the shot table.
- **Private outputs:** `bil-frontier-out/794/run5`. Earlier runs are superseded.
- **Next:** #793, then close out #790.
