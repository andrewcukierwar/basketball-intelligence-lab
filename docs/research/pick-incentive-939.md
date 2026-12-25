# Do teams that own their pick lose more in the spring? Results (#939)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** [Protocol](pick-incentive-939-protocol.md). **Nothing is adopted.**

**There is no sign that owning the pick matters beyond being out of the race.** But few teams had lost their pick, so a small effect cannot be ruled out.

Extra points for such a team in a March or April game, with standard errors:

| Team is | 2004-05 to 2017-18, against an Elo | 2018-19 to 2022-23, against v10 | 2023-24 to 2025-26, against v10 |
| --- | --- | --- | --- |
| Out of the race, owns its pick | −0.42 ± 0.27 | −0.80 ± 0.66 | **−2.75 ± 0.71** |
| Out of the race, pick gone | +0.17 ± 0.64 | −0.94 ± 1.82 | −1.92 ± 1.51 |
| In, with its seed settled | **−4.86 ± 0.86** | −4.07 ± 2.16 | −2.46 ± 1.97 |
| *Teams in these games* | *2,922, 369 and 234* | *546, 59 and 47* | *477, 84 and 51* |

RMSE against v10, change with 95% interval:

| Arm | Judging seasons (1,433 games) | Later seasons (1,023 games) |
| --- | --- | --- |
| `out` | −0.004 [−0.014, 0.006] | −0.025 [−0.038, −0.013] |
| `ledger` | −0.003 [−0.015, 0.009] | −0.025 [−0.039, −0.011] |
| `refit` | −0.003 [−0.016, 0.010] | −0.034 [−0.051, −0.016] |
| `settled` | −0.013 [−0.057, 0.033] | +0.012 [−0.058, 0.080] |

- No arm passes the 99% rule in the judging seasons, so v10 stays. Resampling whole calendar weeks instead of team-pairs' weeks gives the same answer.
- Being out of the race may cost more since 2023-24. That was seen in the reported seasons, so it is a lead for a prospective check and no more.

**The ledger.** 660 first-round picks of the drafts 2005 to 2026, from Wikipedia at pinned revisions. 203 came from another team; one of those went back to it before the draft. For 185 the first trade
was before March 1 of the draft year, for 16 it was later, and 2 left on the day of the draft. 106 notes tell more than one trade. All were read, and nine dates that the rule got wrong are set by hand. The 96 first trades since July 2015 were also compared with the league's transaction log, by the players named in them: a date passes when a named player was traded within a day of it. The log is `player-identity-2026-11-29/player-movement/NBA_Player_Movement.json`, SHA-256 `9de0625c…`. Three days were wrong on the pages themselves and are taken from the log (Denver's pick in 2019, Utah's in 2022, the Clippers' in 2024). For eight other trades no named player fits, because they moved only picks or draft rights, so the log cannot confirm them. Each draft has picks 1 to 30, one from each team's record.

**Limits**

- The ledger tells what happened to a pick, not what was known in March. A protected pick that changed hands counts as gone, although its team may still have hoped to keep it. A swap counts as a trade.
- The pages do not say which picks were owed but kept through a protection, nor how far a protection reached, and they do not cover the 2027 draft. The protocol expected them to name some.
  The acceptance point on protections therefore stays open.
