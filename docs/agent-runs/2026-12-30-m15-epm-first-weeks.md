# M15 · EPM replica: the first four weeks (#1047)

- **Objective:** the maintainer asked for the first four weeks of 2026–27 (minutes, and how ratings become a margin), with four findings from an outside review to use where they help.
- **Changed:** rebuilt listed minutes count fully in a team's first game and fall to half within a few games; a point of the opponent's shift counts half a point of rating; how much lower newcomers start on offense is chosen for 2023–24 and 2026–27 apart.
- **Result:** miss against EPM's margins 1.79 → 1.73 in the first four weeks, 1.53 → 1.47 on all 465 games (r 0.976 → 0.978). The 2024–26 forecasts, not used to choose, 1.97 → 1.92 and 1.71 → 1.62. Ratings hardly moved (all 36 files 0.68 → 0.67). Margin RMSE 14.06 → 14.08: no gain in accuracy.
- **Found:** EPM's exported 2P% and TS% contain the opponent and venue of the team's next game. That explains about half of the overnight 2P% change of players who sat out, and much of why teammates move together.
- **Corrected:** #1053 said that most of the early gap stays even with EPM's own ratings. That test understated the ratings' part (the October 20 file has 103 players). With EPM's ratings the miss of the first four weeks goes from 1.65 to 1.39, about 30% of the squared gap. How the rest divides is not known.
- **Dropped:** a whole structure for each season, other RAPM memories, a lighter summer, usage, steals, turnovers and matchup products in the game model, earlier injury reports, removing players from their old team's list.
- **Not touched:** margins of 2024–26, the January 1 trial, live jobs, any adopted model.
- **Review:** Astra found that the corrected claim and the next-game finding were stated too strongly, and stale numbers. Both diagnoses are now in the scripts, with a direct test on players who sat out.
- **Open:** October ratings (total miss 0.75 on October 26), early margins too narrow (0.89 of EPM's spread). For the maintainer: the live minutes model also lists some players for their old team in the first days of a season. It was not changed.
- [Report](../research/m15-epm-fidelity.md). Branch `claude/issue-1047-game-model`.

## Later the same day: the summer

- **Question from the maintainer:** are our October ratings narrow (0.89) because the RAPM's 300 days run through the summer?
- **Answer: not to any extent we can see.** 0.89 is the spread of the early game margins. With a summer that counts half or a quarter it is 0.896 and 0.890. Offense is as wide early as later. Ten pairs of memory and summer were tried; the best tie with the replica, which stays as it is.
- **Where it is:** EPM's defense restores about 0.04 of the missing 0.11; about 0.07 remains with both of its ratings and could be the age of its files, minutes or the game model. EPM's defense alone takes the early miss from 1.65 to 1.35.
- **Corrected:** the first test of memories was partly faulty (settings shared a process). `scripts/m15_replica_offseason.py` starts a new process for each and has a control. Astra then found that half days made its in-season clock uneven; fixed, tested and rerun. The games used the replica's own game weights and pulls.
- **Next, if wanted:** early team defense.
