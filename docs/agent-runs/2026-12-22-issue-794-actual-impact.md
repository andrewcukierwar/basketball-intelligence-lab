# Issue #794: Actual impact, game attribution and win probability added

- **Objective:** #794, under #790.
- **Branch:** `claude/issue-794-actual-impact`.
- **Done:** season raw, luck-adjusted and luck impact on #551's fit; event-by-event points and win probability credit;
  import barrier test. Report: `docs/research/m12-actual.md`.
- **Decisions:** #551's ridge, prior and record types kept. Shot rates come from the previous season. Time passing, the
  pregame edge and period boundaries are shown as buckets, not spread over players.
- **Checks:** all exact identities hold. Two narrow misses are reported and left alone: unallocated points of 1.01–1.03 in
  four seasons (limit 1), and 2020-21, where raw beat luck-adjusted out of sample.
- **Failed approach:** none dropped. The first run stopped because it demanded a rating snapshot before opening day;
  opening-day snapshots already use only earlier games, as #796 assumes.
- **Private outputs:** `bil-frontier-out/794/run2` (identical to `run1`).
- **Next:** #793, then close out #790.
