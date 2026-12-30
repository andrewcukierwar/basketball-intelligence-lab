# M15 · EPM replica: tonight's opponent through the RAPM (#1047)

- **Objective:** the maintainer passed on an outside review (Astra) of the replica and asked to continue from it. Its first two points: take the largest disagreements with EPM's game forecasts apart, and give the game a real prior of its own instead of half an opponent shift.
- **Changed:** tonight's opponent changes a player's prior and the day's RAPM is solved around it (`scripts/m15_replica_tonight.py`). The hand-picked half is gone; the new form has no number to tune.
- **Result against EPM's margins, 2026–27:** miss 1.47 → 1.44, first four weeks 1.73 → 1.65, early spread 0.89 → 0.91, r 0.978. Later games stay as they were (1.23, 1.24). The 2024–26 forecasts get slightly further away (1.92 → 1.97, 1.62 → 1.69), our own margins of 2021–24 cannot tell the two forms apart. RMSE 14.076 → 14.061. Ratings unchanged.
- **Corrected:** EPM's lead in RMSE (0.20, 95% 0.06 to 0.33 with days drawn again) is more than chance. The report had brushed it aside.
- **Where the gap is** (`scripts/m15_replica_gaps.py`): 23 games of 465 hold 30% of the squared gap. EPM's defense closes most of what we can name. Gaps repeat by team (0.62 points beyond chance, 0.38 with EPM's ratings). EPM's forecasts lean towards whether doubtful players then played, which our T−30 lists do not know.
- **Tried and not kept:** teammates, venue and rest through the RAPM; a separate pull for games (0.5 to 3 times ours); a rating weight that changes with pace, season start, uncertainty, mismatch or home side; two weights for offense and defense; how good the men guarded are; opponents' shooting, threes and free throws allowed.
- **Not done from the review:** scenarios of whole rotations, turnovers forced relative to the ball handler, one joint solve of offense and defense, an arm optimized for outcomes, and a blend with APEX and JALEN. The last two are the maintainer's call.
- **Not touched:** margins of 2024–26, market columns, the January 1 trial, live jobs, any adopted model.
- **Open:** defense by team early in the season. Better news about doubtful players would need a new source, which needs approval.
- [Report](../research/m15-epm-fidelity.md). Branch `claude/issue-1047-game-prior`.
