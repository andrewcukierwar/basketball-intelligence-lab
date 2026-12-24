# Where JALEN v1 loses accuracy, 2018-19 to 2024-25 (#913)

**Date** 2026-12-23 · **Issue** #913 (feeds #915, #916, #909) · **Evidence class** Experimental diagnosis of sealed forecasts, `retrospective_exposed`, `prospective_claim: false`

No 2025-26 or 2026-27 result was loaded: every loader used here stops at 2024-25. Closing lines (#671) are a yardstick only. They choose nothing (ADR-0084, ADR-0095, ADR-0114).

## Summary

- `joint_context` and the close are level: RMSE 13.208 and 13.202 over 8,282 games, a difference of +0.005 [−0.045, +0.059]. No single leak explains a gap, because there is hardly one.
- Averaging the two after the fact gives 13.147. About 0.06 is a rough guide to how much pregame information the model still lacks, so gains of 0.01 to 0.03 are large here.
- Two sources of real gain came out of the diagnosis. The ratings add players up too simply (about −0.010), and the T−30 forecast does not know who will start (about −0.019).
- Several suspected causes did not show up in these seasons: a slow October and November, new-team games, high-absence games, and overconfidence in 60–80% home favorites.

## Sliced against the close

Difference is model RMSE minus closing-line RMSE, with a 95% interval from 4,000 week resamples. These are about 50 overlapping slices, so two or three intervals should miss zero by chance.

| Slice | Games | Model | Close | Difference | Home bias |
| --- | ---: | ---: | ---: | --- | ---: |
| All | 8,282 | 13.208 | 13.202 | +0.005 [−0.045, +0.059] | +0.30 |
| October–November | 1,819 | 12.744 | 12.788 | −0.044 [−0.166, +0.074] | −0.24 |
| December–January | 2,905 | 13.438 | 13.401 | +0.037 [−0.042, +0.114] | +0.29 |
| February–March | 2,646 | 13.147 | 13.214 | −0.068 [−0.145, +0.004] | +0.41 |
| **April on** | 824 | 13.629 | 13.451 | **+0.178 [−0.004, +0.362]** | +1.19 |
| Team games 1–5 | 500 | 13.546 | 13.503 | +0.042 [−0.273, +0.343] | +0.83 |
| Most absences, top third | 2,761 | 13.212 | 13.230 | −0.018 [−0.115, +0.079] | +0.63 |
| Most new-team minutes, top fifth | 1,657 | 12.932 | 13.018 | −0.086 [−0.220, +0.043] | +0.53 |
| Most rookie minutes, top fifth | 1,657 | 13.244 | 13.210 | +0.033 [−0.087, +0.151] | +0.61 |
| **Middling thin-history minutes** | 2,484 | 13.156 | 13.058 | **+0.098 [+0.001, +0.198]** | +0.17 |
| Most late scratches, top fifth | 1,657 | 10.811 | 10.744 | +0.067 [−0.105, +0.242] | +0.96 |
| **2020-21** | 1,080 | 13.774 | 13.580 | **+0.194 [+0.051, +0.356]** | +1.34 |
| 2021-22 | 1,230 | 13.449 | 13.637 | −0.188 [−0.294, −0.085] | +0.65 |

The other five seasons are all within 0.03 of the close. "Late scratch" and "minute error" slices are chosen by what happened in the game, and blowouts change both, so read them only against the close. 2020-21 was played in empty arenas, and the model kept most of its usual home edge.

**Win probability.** Home teams given 60–70% (average 0.649) won 0.654 of 1,411 games. Those given 70–80% (0.749) won 0.751 of 1,263. The 2026-27 overconfidence that #915 asks about has no counterpart here, so it does not justify a new calibration.

**Leftover form.** A team's recent forecast errors do not predict its next one. The slope is −0.02 ± 0.02 on the last 5 games and +0.02 ± 0.04 on the season so far.

## Ranked by what fixing it was worth

Measured on games 2018-19 to 2024-25 by changing one thing at a time. "Lab" is a fast stand-in for BIL-Joint with an RMSE of 13.226, against 13.221 for the exact model. Everything learned was learned on earlier dates only. These numbers guided the design, so they flatter it.

| Rank | Leak | Change in RMSE | Reachable before tip? |
| ---: | --- | --- | --- |
| 1 | Projected 20-minute players who sat out | −0.020 [−0.030, −0.010]; −0.132 in the 1,217 games where it happened | Partly |
| 2 | Starting fives unknown at T−30, using the five who did start | −0.019 [−0.031, −0.009] | Nearly: announced 15–30 minutes before, and a late change would differ |
| 3 | Players added up as if talent did not overlap | −0.010 [−0.017, −0.002] | Yes, now |
| 4 | Players 33 and over, low-minute players and minute trends misjudged by the box prior | −0.010 [−0.021, +0.002] | Yes, now |
| 5 | Player tracking missing from the box prior | −0.003 [−0.012, +0.005] | No live feed |
| 6 | Players still projected for a team they had left | −0.000 [−0.006, +0.006] | Yes; 99% of 2,724 drops were right |
| 7 | New players missing from opening-night minutes | +0.000 [−0.004, +0.006]; misplaced minutes 77 → 46 per team | Yes, with preseason box scores |

Rank 1 is a ceiling with hindsight. The T−30 report already lists most absences. Of projected 20-minute players it did not list, 1.1% sat out, and 39% of those were coach's decisions, which no report can carry.

## What was tried and did not help

- **Four factors (#916).** Turnovers, shot chances and free throws were each filtered as separate skills. They added 0.2, 0.8 and 1.5 units of possession log-likelihood to a model whose ratings add 1,793. The three existing targets already carry them.
- **Lineup fit (#916).** Shooting, rim protection, ball handlers, passing and rebounding on the floor together were tested in 28 combinations on 1.62 million possessions. Spacing terms had |t| below 1. The three strongest all concern talent, not fit, and kept one sign in all seven seasons: the squared sum of offensive ratings (t −7.2), the best offensive rating (t +4.8), and offense times opposing defense (t −3.8). They became rank 3.
- **Familiarity.** Possessions already played together had t +1.9 on offense and changed sign between seasons.
- **Faster or slower drift, larger team effects, half the skill variance:** +0.001 to +0.002, all worse.
- **No team effects (#909):** +0.004 [−0.002, +0.009] for games. Team ratings on Hoop Impact Bench's rules got slightly closer.
- **Clipped margins, or margins adjusted for shooting luck, as the head's target:** worse by 0.02 to 0.35.
- **Refitting the ratings with talent overlap inside the filter:** +0.003, worse than applying it afterwards.

## Player ratings on Hoop Impact Bench's rules

Rebuilt from this project's box scores with HIB's own calculation, averaged over the seven seasons. #909 expected the ratings to be too compressed. They are too **spread out**: team margins move 0.85 for each 1.0 of rating. One reason is that ratings give lopsided minutes little weight, while real margins include them. A scale learned on earlier seasons, 0.73 to 0.86, fixes most of it. The site can apply that to displayed ratings without changing a forecast.

### HIB's own preseason board, 2020-21 to 2024-25

HIB also publishes a historical board. It uses one rating per player, fixed on opening night, and HIB's own games and minutes. Its 2025-26 rows were dropped before anything was computed. Published scores, including EPM's, are a comparison only. No outside rating was read or used.

| Rating | Net error, centered | Game R² |
| --- | ---: | ---: |
| GRBNU | 2.670 | 0.197 |
| LOKI | 3.029 | 0.192 |
| xPM | 2.656 | 0.186 |
| **JALEN v1** | **3.053** | **0.176** |
| EPM, current model | 3.202 | 0.174 |
| Pulse | 2.802 | 0.170 |
| OpenRAPM | 2.859 | 0.166 |
| xRAPM | 3.173 | 0.165 |
| DARKO | 3.142 | 0.156 |
| LEBRON | 3.139 | 0.145 |
| Last season's team margin | 3.836 | 0.092 |

On game R², which ignores scale, JALEN v1 is level with EPM and behind three others. Its spread is again too wide (slope 0.77): scaled by earlier seasons, its error over the last four falls from 3.08 to 2.87. Most histories here were generated by today's models, not archived at the time, and HIB says so for LOKI and EPM. Source: [hoop-impact-bench](https://github.com/lumahoops/hoop-impact-bench) `launch/full-forecast.json` at `c8819753`.

## Data inventory

| Input | On disk | Seasons | Gap |
| --- | --- | --- | --- |
| Player tracking box scores (#672) | Yes | 2013-14 to 2025-26 | No live 2026-27 feed; hustle has no mirror |
| Synergy, dribble and closest-defender splits (#673) | Yes, season level | 2015-16 on | Lag-1 use only |
| Matchups (#486) | Yes | 2017-18 on | None for this work |
| Starters and reasons for absence (#670) | Yes | 2014-15 to 2025-26 | Known after the game; a live pregame feed is missing |
| Transactions (#217, #674) | Yes | 2015-07 on | Same-day moves carry no clock time |
| College, G League and draft (#674) | Yes | Uneven | Weak ID links before 2016 |
| **Preseason box scores** | **New here** | 2014-15 on, except 2019-20 | About 4 games per team since 2017 |
| Pregame starting fives | No | — | Needs a maintainer-run collector (ADR-0051) |

**Preseason path.** `sportsdataverse/hoopR-nba-stats-raw` (CC-BY-4.0, admitted for tracking in ADR-0090) also stores preseason games, IDs `001`, under `nba_stats/json/boxscoretraditionalv3`. A sparse checkout at the pinned commit `7f342b77` took seconds and 22 MB for 817 games. GitHub is the only host contacted. Older sources on disk have no preseason player lines.

**Starting fives.** ADR-0051 lets the maintainer run a collector for them, from the NBA's public CDN or ESPN's public JSON. Agents may write it but not request NBA hosts, so no NBA response was captured or checked here. ESPN's summaries, already collected before each game, held no starters for 72 games ([details](m14-tipoff.md#what-is-not-known)). The rule in `bil.models.starting_fives` takes fives from any source and leaves the T−30 minutes alone unless it gets exactly five per team.
