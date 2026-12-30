# M15 · EPM replica refitted for likeness (#1047)

- **Objective:** the maintainer asked on 2026-12-30 to replicate EPM at all capture points, this season's game forecasts included, before any lesson is applied to JALEN or APEX.
- **Result:** r 0.967 over all 36 exports (0.973 on five 2022–23 exports not used in the structural search, before 0.909); game forecasts of 2026–27 r 0.972, 1.61 points apart. [Report](../research/m15-epm-fidelity.md).
- **How:** a prior-centered RAPM is linear in its prior. So EPM's ratings could be inverted for the form of its prior and targets. The SPM's weights come from our own outcomes; EPM calibrated the skills' memory and pull and the priors' size.
- **Main finds:** luck-free points on defense only; memory by possessions; matchup and rim stats on defense; ratings drawn in for players with few minutes; an opponent adjustment per game.
- **Failed or dropped:** the skills package's context and related skills (less like EPM); shifts for teammates, home and rest; EPM's listed minutes instead of ours; one shared set of stats for both sides.
- **Bugs fixed on the way:** an empty league rate on the first days had blanked three-point % and then all refitted skills. The script now stops on empty skills or features.
- **Fixed after review:** skills are now those of each file's morning, last games included; a game's fallback rating no longer uses later games; the 11 choosing dates are now explicit.
- **Open:** defense (0.94 to 0.95; about 0.96 is the best we saw with these inputs), a narrower spread this season.
- **Untouched:** the January 1 trial, live jobs, margins of 2024–26. Nothing adopted. #1047 stays open.
- **Branch:** `claude/issue-1047-fidelity`.
