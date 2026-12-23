# Rest-of-season box-score projections (#799)

**Experimental**, `retrospective_exposed`: the seasons were already used in earlier work. No EPM or market data.

## Question

How well can a player's remaining games, minutes and box-score stats be forecast in the middle of a season, against carrying the season
averages forward?

## Method

`bil.evaluation.m13_outlook` stands at four dates a season (December 1 and 22, January 15, February 15; later in 2020-21), from 2016-17 to 2025-26.
A forecast uses only games before that morning, and the planned length of the season (82 games; 72 in 2020-21).

- **Rates per 36 minutes** come from DARKO+'s filter (#837), as #792 uses it. Nothing was refitted. Its settings were chosen on these seasons.
- **Minutes when playing** is a regression on the season average, the last 8 games, and last season's average.
- **Share of the team's games played** is a regression on the share so far, last season's games, the last 10 games, the current run of missed games, and
  the player's role.

Both regressions are refitted for each scored season on earlier seasons only. Players need 12 minutes a game this season or over their last 8
games. "FG impact" is makes above what the group's average percentage would give on the same shots; so is "FT impact".

Per-game errors weigh each player by the games they went on to play, so players who never played again do not count. Games and totals count every
player once at each date, also those who never played again. 2019-20 is left out of games and totals: it stopped in March 2020.

An independent review found that the first version used the number of games each team really went on to play. That only mattered for 2019-20 and
2020-21. The table is from the corrected version; the fitted coefficients did not change.

## Results

Root-mean-square errors, ours / season averages. Both periods were scored in one run of the final code, with a
method set in advance. Neither is untouched data: earlier studies used all these seasons.

| | 2019-20 to 2022-23 | 2023-24 to 2025-26 |
| --- | ---: | ---: |
| Games played | 10.18 / 12.47 (-18.3%) | 10.67 / 13.23 (-19.3%) |
| Minutes a game | 3.77 / 4.12 (-8.6%) | 3.94 / 4.35 (-9.4%) |
| Points a game | 2.52 / 2.76 (-8.9%) | 2.51 / 2.80 (-10.5%) |
| Rebounds a game | 0.95 / 1.05 (-9.9%) | 0.98 / 1.10 (-11.4%) |
| Assists a game | 0.75 / 0.79 (-6.1%) | 0.78 / 0.84 (-7.7%) |
| Threes a game | 0.42 / 0.47 (-10.3%) | 0.41 / 0.46 (-11.2%) |
| Steals a game | 0.23 / 0.31 (-25.1%) | 0.25 / 0.32 (-21.3%) |
| Blocks a game | 0.20 / 0.25 (-20.6%) | 0.20 / 0.24 (-16.0%) |
| Turnovers a game | 0.37 / 0.43 (-14.3%) | 0.38 / 0.45 (-15.2%) |
| FG impact (makes) a game | 0.34 / 0.44 (-23.5%) | 0.33 / 0.44 (-25.6%) |
| FT impact (makes) a game | 0.16 / 0.20 (-22.3%) | 0.15 / 0.20 (-25.9%) |
| Points, total | 162.98 / 191.27 (-14.8%) | 173.80 / 209.01 (-16.8%) |
| Rebounds, total | 61.62 / 73.54 (-16.2%) | 68.67 / 82.15 (-16.4%) |
| Assists, total | 42.17 / 48.72 (-13.4%) | 44.88 / 52.54 (-14.6%) |
| Threes, total | 21.74 / 25.54 (-14.9%) | 23.24 / 27.45 (-15.3%) |
| Steals, total | 11.82 / 15.45 (-23.5%) | 12.91 / 16.70 (-22.7%) |
| Blocks, total | 9.58 / 11.95 (-19.8%) | 10.36 / 12.26 (-15.5%) |
| Turnovers, total | 19.91 / 25.20 (-21.0%) | 21.97 / 28.23 (-22.2%) |
| FG impact (makes), total | 11.99 / 16.14 (-25.7%) | 12.60 / 17.29 (-27.2%) |
| FT impact (makes), total | 5.53 / 7.50 (-26.3%) | 5.58 / 7.66 (-27.1%) |

The projections win in every line and both periods.

## Use

`bil.live.outlook` runs it nightly with `outlook.json`, fitted on all ten seasons. A player's team is the current roster's, so the games left are right
after a trade.

## Limits

- It does not know about injury news except through missed games: a star ruled out yesterday for the season still looks available for a few games.
- It gives averages, without a range.
- Players with no game this season are left out.
