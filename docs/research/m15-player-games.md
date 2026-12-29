# M15 · The table of player-games (#1031, delivery 1 of #1038)

**Built and checked. No model uses it yet and no job is installed.** Evidence class: **Original** assembly of **Documented** NBA counts. Values before today are **retrospective**: they are what the NBA serves now.

One row per player and game, 796,949 rows in 38,451 games, 1996–97 to December 26, 2026. Regular season and playoffs, as in APEX; play-in games and cup finals are left out, as there. It holds the 28 stats of [the plan](m15-skills-challenger-plan.md), plus rebounds per possession for the years without rebound chances. Each stat has a count `n_` and its opportunities `d_`. Both are null when the league did not record it, so a zero always means none.

## How it is made

```sh
# Once: matchup pairs of the finished seasons (2.2 GB from GitHub, about three minutes)
python -m bil.data.player_games history CLONE HISTORY
# Each morning, after the APEX source bundle: this season's files, then the whole table
python -m bil.data.player_games morning UPSTREAM HISTORY CLONE OUT
```

Tracking, hustle and matchups of 2026–27 come from the publisher's GitHub mirror. No NBA host is contacted. The morning build takes about 10 seconds. It stops if a field is missing or renamed, or if a source lacks more than half of the latest 30 games, and its manifest lists every input hash and each game a source lacks.

## Coverage

| Source | From | Lowest share of player-games recorded in any season |
|---|---|---|
| Box score | 1996–97 | 100% |
| Possessions on the floor, counted from lineups | 1996–97 | 97.5% of minutes; the rest is estimated and marked |
| Tracking | 2013–14 | 98.3% (2019–20) |
| Hustle | 2016–17; box-outs 2017–18 | 99.3% (2018–19) |
| Matchups | 2017–18 | 99.4% (2017–18) |
| Shot clock | 2013–14 | 99.6% of shots. Not in the table, as no skill uses it |

In 2026–27, 465 games are in. 11 lack lineups, two lack tracking and one has impossible matchup times.

## What the data needed

- **Matchup possessions counted twice.** In 65 games running of March 2019 and three later ones the NBA gives double the possessions, but not double the shots. Halved, they fit real floor time as well as other games do (correlation 0.9988 in both groups). Our older matchup tables have the same values uncorrected.
- **Games recorded in part.** A few have a fraction of the usual touches, passes, rebound chances or rim shots. Only the stat that failed is null, below fixed floors, so a later game can never change an earlier flag.
- **Estimated possessions** from the box score run 2% high in each of 31 seasons (ratio 0.976 to 0.984). One constant corrects them.
- **Twos faced by a shot blocker** are the opponent's twos in the game times his share of the minutes, not a count of those taken while he was on.
- **Fewer rebound chances than rebounds** in up to 0.7% of a season's rows. Chances are raised to the rebounds and the row is marked.

## A finding that matters for the skills

League rates of tracking stats are not stable. Some drift, and some jumped in the first week of 2026–27:

| Per possession on the floor | 2017–18 | 2022–23 | 2025–26 | 2026–27 |
|---|---:|---:|---:|---:|
| Touches | 0.862 | 0.811 | 0.828 | **0.766** |
| Rim shots defended | 0.0510 | 0.0546 | 0.0529 | **0.0436** |
| Contested shots | 0.129 | 0.092 | 0.082 | 0.077 |
| Box-outs | 0.0611 | 0.0117 | 0.0118 | 0.0126 |

The 2026–27 drop is as large against the same months of earlier seasons and holds in every week, while passes per possession rose. That points to a new way of counting rather than missing data (**Inferred**; we found no announcement). A model reading raw values would think every rim protector got 18% less active this fall. Stage 1 therefore measures each player against the league of the same time.

## Checks

| Check | Result |
|---|---|
| Mirror tracking against the frozen table, 2025–26 | Equal on all 34,587 shared rows |
| New matchup parser against our reviewed tables, 2017–18 to 2025–26 | Possessions, shots, threes and turnovers equal on every row |
| Everything from February 1, 2026 altered | 0 of 773,967 earlier rows changed; all 22,982 later rows did |
| Built twice from the same inputs | Same hash |

The first run of the third check found 37,849 rows that differed by at most 3·10⁻¹⁴, from summing in another order. Values are now rounded to six decimals.

`n_guarded_usage`, how much offense the guarded players usually carry, uses only their games before that day.
