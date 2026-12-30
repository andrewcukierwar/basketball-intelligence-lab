# M15 · EPM replica: the first four weeks (#1047)

- **Objective:** the maintainer asked for the first four weeks of 2026–27 (minutes, and how ratings become a margin), with four findings from an outside review to use where they help.
- **Changed:** rebuilt listed minutes count fully in a team's first game and fall to half within a few games; a point of the opponent's shift counts half a point of rating; how much lower newcomers start on offense is chosen for 2023–24 and 2026–27 apart.
- **Result:** miss against EPM's margins 1.79 → 1.73 in the first four weeks, 1.54 → 1.47 on all 465 games (r 0.976 → 0.978). The 2024–26 forecasts, not used to choose, 1.97 → 1.92 and 1.71 → 1.62. Ratings hardly moved (all 36 files 0.68 → 0.67). Margin RMSE 14.06 → 14.08: no gain in accuracy.
- **Found:** EPM's exported 2P% and TS% are for the team's next game, with its opponent and venue. That explains why players who sit out move together.
- **Corrected:** #1053 said that most of the early gap stays even with EPM's own ratings. The test was wrong (the October 20 file has 103 players). Most of the early gap is in our October ratings.
- **Dropped:** a whole structure for each season, other RAPM memories, a lighter summer, usage, steals, turnovers and matchup products in the game model, earlier injury reports, removing players from their old team's list.
- **Not touched:** margins of 2024–26, the January 1 trial, live jobs, any adopted model.
- **Open:** October ratings (total miss 0.75 on October 26), early margins too narrow (0.89 of EPM's spread). For the maintainer: the live minutes model also lists some players for their old team in the first days of a season. It was not changed.
- [Report](../research/m15-epm-fidelity.md). Branch `claude/issue-1047-game-model`.
