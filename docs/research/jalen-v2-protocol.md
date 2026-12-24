# JALEN v2: protocol before 2025-26 is opened (#909, #915, #916)

**Original** model, **Experimental** result. `retrospective_exposed`, `prospective_claim: false`.
Question: do two additions improve JALEN v1 ([BIL-Joint Context](m12-bil-joint-context.md), #868) on a season that played no part in designing them? No change to v1, v10, enrollment, live jobs or anything in 2026-27.

## Data split

- **Design:** 2018-19 to 2024-25. Every number below comes from these seasons, whose loaders stopped at 2024-25.
- **Locked:** 2025-26, scored once by `jalen_v2_run final`. v1 itself was scored on this season in #863 and #868, so it is not new to the project. It is new to this design.
- **Untouched:** 2026-27. Not loaded, scored or inspected.

## The model

`jalen_v2` is v1 with two additions. The filter, its settings, the game head and the seeding and rotation adjustment are #863's, v10's and #868's, unchanged.

1. **Player signals.** Eleven facts known before each day move the box prior: age past 32 and past 35, age under 23, low and high minutes, no recent game, minutes trend this month and this season, newness to the league, veteran mileage, and time missed. An online ridge learns 22 weights per target from possessions on earlier days since 2010-11. Its pull is 400,000 possessions per weight, and each season has its own league average.
2. **Talent overlap.** Three terms are added to the lineup's sum of ratings: the squared sum of its offensive ratings, its best offensive rating, and its offense times the opposing defense. Each season uses weights fitted once, on regular-season possessions of all earlier seasons since 2016-17, against ratings from the morning of each game. 2016-17 has no earlier season and stays additive. The fit also rescales the plain offense and defense sums: each gets its weight with the three terms divided by its weight without them (about 1.12 and 0.94).

   A game needs averages over who is on the floor, and each player is there with chance minutes ÷ 48. The projection does not say who plays together, so these are two approximations, not one lineup model. The squared sum assumes exactly five players and uses Hájek's variance for a fixed-size draw. The best rating treats players as independent. The offense and defense product uses average sums, and half of it goes to each side.

`jalen_v2_fives` is the same model with projected minutes redone from the five who started. It is a **retrospective stand-in** for the lineups announced 15–30 minutes before tip: the fives come from finished box scores, and the two differ when a starter drops out after the announcement. No timestamped historical lineups are on disk.

- A regular starter started at least 60% of his last 5 appearances and has at least 3. Left off the five, he keeps his minutes times the share of such players who still played on earlier days. That share starts at 3 of 6.
- A starter gets at least 16 minutes, or 18 if he was not projected. Then the team is scaled to 240.

It uses more information than v1's T−30 forecast, so it is compared for scale and decides nothing.

`jalen_v2_additive` leaves out the second addition. Descriptive only.

## How the design was chosen

About 60 variants were tried on the design seasons, mostly on a fast stand-in for BIL-Joint. [The forensic report](m14-forensics.md) lists the ones that failed. Two choices need stating:

- The signals were picked from seven groups by possession likelihood, then checked on games. Tracking features did as well on possessions but not on games, and have no live feed, so they are out.
- The three overlap terms were the strongest of 28 lineup features. Each kept one sign in all seven seasons, as did two weaker terms that were left out.

Selection favors the candidate on the design seasons. That is what 2025-26 is for.

## Lock and decision

1. Commit this file and the code, and get independent review.
2. `build` forecasts every game, seals the forecasts and ratings by hash, and scores only through 2024-25. Commit its record as `jalen-v2-design.json`.
3. `final` checks that record, this file, `src` and every sealed file first. It then leaves a marker in the git folder that all worktrees share, and scores 2025-26. A second attempt is refused, from any copy and even if the first one failed.

**Primary:** margin RMSE of `jalen_v2` minus `joint_context` on 2025-26, on #863's games, with a 95% paired week bootstrap (10,000 draws, seed 535).

- **Beats v1** if the interval's upper end is below zero and win log loss is at most 0.001 worse.
- **Recommend v2 for enrollment** if the RMSE difference is zero or lower and log loss is at most 0.001 worse. One season cannot resolve a gain near 0.01, whose interval is about ±0.03, so this is a check against harm and not proof of gain.
- Otherwise keep v1 and report v2 as a failed candidate. There is no second candidate and no retuning on 2025-26.

**Also reported, deciding nothing:** `jalen_v2_fives` minus `jalen_v2` and v1; v2 against `joint`, v10 and the additive version; all eight seasons together, marked as mostly design data; and player ratings on Hoop Impact Bench's rules with this project's box scores, raw and after one scale learned on earlier seasons. The #671 closing-line comparison runs last, with `bil_xrapm_pure_run close` on `final`'s folder.

Enrollment and any live change still need the maintainer's approval.
