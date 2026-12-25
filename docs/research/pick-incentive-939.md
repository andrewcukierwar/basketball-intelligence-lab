# Do teams that own their pick lose more in the spring? Results (#939)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** [Protocol](pick-incentive-939-protocol.md). **Nothing is adopted.**

**Owning the pick adds nothing that the standings do not already say.** Teams out of the race lose by a little more than expected, whether or not the pick is theirs.

Extra points for such a team in a March or April game, with standard errors:

| Team is | 2004-05 to 2017-18, against an Elo | 2018-19 to 2022-23, against v10 | 2023-24 to 2025-26, against v10 |
| --- | --- | --- | --- |
| Out of the race, owns its pick | −0.42 ± 0.27 | −0.84 ± 0.61 | **−2.75 ± 0.71** |
| Out of the race, pick gone | +0.11 ± 0.60 | −0.66 ± 1.69 | −1.92 ± 1.51 |
| In, with its seed settled | **−4.81 ± 0.85** | −4.52 ± 2.04 | −2.47 ± 1.97 |

RMSE against v10, change with 95% interval:

| Arm | Judging seasons (1,568 games) | Later seasons (1,023 games) |
| --- | --- | --- |
| `out` | −0.004 [−0.012, 0.003] | −0.025 [−0.040, −0.010] |
| `ledger` | −0.004 [−0.014, 0.005] | −0.026 [−0.044, −0.006] |
| `refit` | −0.004 [−0.015, 0.006] | −0.034 [−0.057, −0.010] |
| `settled` | −0.018 [−0.050, 0.008] | +0.011 [−0.031, 0.052] |

- No arm passes the 99% rule in the judging seasons, so v10 stays.
- Being out of the race may cost more since 2023-24. That was seen in the reported seasons, so it is a lead for a prospective check and no more.
- Few teams had lost their pick: 401 of 2,415 team-games in the old seasons, 63 of 546 and 80 of 449 later. A small difference would not show.

**The ledger.** 660 first-round picks of the drafts 2005 to 2026, from Wikipedia at pinned revisions. 203 were made by another team. The pages give no date for 65 of those, mostly before 2012, and they count as gone
all season. Each draft has picks 1 to 30, one from each team's record.

**Still missing.** The pages do not say which picks were owed but kept through a protection, nor how far a protection reached, and they do not cover the 2027 draft. The protocol expected them to name some.
The acceptance point on protections therefore stays open.
