# Game and team totals head (#791)

- **Issue:** #791; parent #790. **Branch:** `claude/issue-791-totals-head`
- **Evidence:** `retrospective_exposed`, `prospective_claim: false`. Nothing is promoted, installed or enrolled.
- **Timing:** the issue defers this past December 31 so it does not compete with the margin sprint. That sprint's offline
  work was finished or waiting on the maintainer, whose run order put this track next.

## Outcome

`full` (team states, xRAPM offence and defence, whistle, context) is the research totals head. Total RMSE is 18.466 on
development and 18.214 on stress, against 18.834 and 18.722 for the last-10 rolling baseline. Its 80% ranges hold 80.1%
of stress games. [Report](../research/m12-totals-head.md) · [protocol](../research/m12-totals-protocol.md)

## Independent review

Astra 6.3, medium effort, read-only, on the code, tests and protocol. The report was not in its scope.

| Finding | Action |
| --- | --- |
| Error window was 1,095 days, not three seasons | fixed, rerun; selection and point scores unchanged |
| A game before the first weekly ratings would read the last ones | now raises; it never happened in these runs |
| Early 2021-22 ranges use a stand-in for v10's errors | kept, because v10 has no earlier forecasts; now disclosed |
| Rounded export could miss its sums by 0.0001 | fixed |
| Team states use yesterday's games | kept: it is the written rule and what v10's minutes do. The test now uses the real maturity date |

No second review was run.

## Not done

- Closing totals comparison: waits on #784.
- Referee crews: no pregame assignment evidence (#563).

## Next

#792 (player stat lines) can read `forecasts.csv` for pace, team totals and blowout chance. #795 needs #792 as well.
