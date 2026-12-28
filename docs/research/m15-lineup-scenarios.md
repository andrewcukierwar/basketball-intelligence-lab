# M15 · A ratio for benched regulars, and draws over who plays (#1005)

**Experimental. Nothing is adopted or proposed.** Follows [the late-lineup study](m15-late-lineups.md): same sources and measures, no refit of the head, starters and inactives from postgame records (live gain **Inferred**). Plans were posted before each run: [the arms](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1005#issuecomment-8156302680) and [the replication](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1005#issuecomment-8156506234).

- **Ratio rule:** a regular who is off the five but not inactive keeps his projected minutes times a ratio learned from earlier days (0.70 at the end). The live rule keeps about 0.4.
- **Draws at T−30:** 40 draws per game. Each player plays or not by his own chance, and those who play share 240 minutes. The forecast is the mean over the draws.
- **Draws at tip:** the same, but starters always play and inactive players never do.

Each arm less T−30, regular season, 95% intervals from whole-week draws. Negative is better.

| Arm | Seasons | Minutes error | Margin RMSE | Log loss |
|---|---|---|---|---|
| Ratio rule | 2021–24 | −0.79 [−0.90, −0.69] | −0.0101 [−0.0209, +0.0005] | −0.0005 [−0.0012, +0.0001] |
| Ratio rule | 2018–21 | −3.55 [−4.18, −2.92] | −0.0258 [−0.0611, +0.0060] | −0.0016 [−0.0034, +0.0001] |
| Draws at T−30, first run | 2021–24 | +0.34 [+0.31, +0.38] | −0.0031 [−0.0077, +0.0016] | −0.0001 [−0.0003, +0.0002] |
| Draws at T−30, new draws | 2021–24 | +0.36 [+0.32, +0.40] | +0.0010 [−0.0038, +0.0063] | +0.0000 [−0.0003, +0.0003] |
| Draws at T−30, replication | 2018–21 | +0.48 [+0.42, +0.55] | −0.0019 [−0.0078, +0.0038] | +0.0001 [−0.0003, +0.0004] |
| Draws at tip, first run | 2021–24 | −0.83 [−0.94, −0.74] | **−0.0125 [−0.0237, −0.0023]** | −0.0006 [−0.0012, −0.0000] |
| Draws at tip, new draws | 2021–24 | −0.82 [−0.92, −0.73] | −0.0100 [−0.0216, +0.0004] | −0.0005 [−0.0010, +0.0001] |
| Draws at tip, replication | 2018–21 | −3.86 [−4.48, −3.24] | −0.0127 [−0.0457, +0.0181] | −0.0009 [−0.0027, +0.0009] |

## What it says

- **Draws at tip passed the rule once, and the replication gives only weak support.** Over the three earlier seasons together the gain is the same size, but the interval includes zero, and the seasons disagree: +0.008, −0.011 and −0.037. With other random draws it also includes zero on 2021–24. By the read-out fixed beforehand, this is not a proposal. Forty draws are too few for effects this small: a later plan should fix more draws or several seeds beforehand.
- **The ratio rule is the better way to turn the lists into minutes.** It beats T−30 and the live rule on minutes in all six seasons (0.87 and 0.86 a team less error than the live rule). Its margin gain has the same sign in both periods and never excludes zero.
- **On margin nothing separates the new arms from the live rule.** Its error was even slightly lower than theirs in every run, within noise. Better minutes for bench players move the margin little.
- **Averaging over draws at T−30 adds nothing.** The forecast is close to linear in minutes. The spread of the draws, about 0.5 to 1.1 points, did not say reliably which games are harder: the thirds changed order with other draws. It is small beside a margin error of 13.
- The gain in minutes is much larger in 2018–19 (−6.6 a team for the ratio rule) than later (−0.7 to −1.8). Probably the T−30 projection then had fewer injury reports to use (**Inferred**).

In six team-games of 2021–24 fewer than eight players were available to draw from, so those draws stay thin. Players are drawn independently, which is not how injuries and rest days fall. Nobody's possessions or shots are reassigned beyond minutes. So joint scenarios with shifted usage remain open on #1005.

The first run seeded its draws in another way than the committed script, so its two rows will not reproduce exactly. The other rows do. Each run takes about six minutes:

```sh
R="$PWD/artifacts/apex-upstream/2026-12-27/refresh-20261227T160806Z"
.venv/bin/python scripts/m15_lineup_scenarios.py "$R" OUT.json 2024 1
.venv/bin/python scripts/m15_lineup_scenarios.py "$R" OUT.json 2021
```
