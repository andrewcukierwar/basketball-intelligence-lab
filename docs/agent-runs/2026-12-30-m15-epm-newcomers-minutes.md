# M15 · EPM replica: newcomers and minutes (#1047)

- **Objective:** the maintainer asked to get closer to EPM, using two notes from an outside review: game minutes (opening night), and ratings of rookies and little-used players.
- **Cause found for rookies:** the replica's rows took size, position and draft pick from a player index that ends with the 2025 class. New players of 2026–27 counted as average-sized and undrafted (76 in the rows, 66 of whom have played). `m15_replica_skills27.py rows` now reads `m15-newcomers-2027-v1`. APEX's daily build already did. Heights and positions there are from a roster of December 28, applied to the whole season.
- **Also changed:** the ratings know a player's pick, seasons and possessions so far, with an offset for new players calibrated on EPM; the skills' memories were read again; the structure is chosen on 2023–24 and 2026–27 dates by half of the players and averaged over the best six; games use half our T−30 minutes and half EPM's kind of minutes a game, rebuilt from our data, with any excess taken from the end of the bench.
- **Result, players excluded from this round's search** (both halves had been seen before): total r 0.977 in 2023–24, 0.970 in 2026–27. All 36 files: 0.967 → 0.974. Rookies on December 15: 0.81 → 0.87. Games of 2026–27: r 0.972 → 0.976, miss 1.61 → 1.53.
- **Dropped:** college and EuroLeague stats; the new minutes as an input of the ratings; other minute mixes.
- **Failed approach worth knowing:** college stats looked helpful until the missing size and pick were found. Check that inputs exist for the newest players before adding new ones.
- **Review:** Astra found that some teams' minutes did not add up to 240, that a diagnosis used files from after a game, and wording that went too far. All fixed.
- **Not touched:** margins of 2024–26, the January 1 trial, live jobs, any adopted model.
- **Open:** rookies, defense beyond r 0.95, this season's spread, the first four weeks of games, which hardly improved (1.83 → 1.82). This note first said that most of that gap stays with EPM's own ratings. That was wrong, see the [next handoff](2026-12-30-m15-epm-first-weeks.md): most of it is in our October ratings.
- [Report](../research/m15-epm-fidelity.md). Branch `claude/issue-1047-rotations`.
