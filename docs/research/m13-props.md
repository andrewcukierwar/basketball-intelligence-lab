# Chances of player stats, alone and together (#800)

**Experimental**, `retrospective_exposed`: earlier work used all these seasons. No betting lines or prices were used, so this says nothing about beating a
sportsbook.

## Question

#800 allows a probability on the site only if it is calibrated: of all things given a 30% chance, about 30% must happen. #792 tested single stats, and #795's
simulator had two known weak spots (it links the two teams' scores too strongly, and its combined ranges were a little narrow). Are the chances the site would
show good enough, for each kind of question?

## Test

`bil.evaluation.m13_props` rebuilds the live pipeline's inputs for every game of 2021-22 to 2025-26 (walk-forward) and simulates each 2,000 times. It then draws
random questions about players with 12 or more projected minutes who played: at least or fewer than a number whose chance is between 15% and 85%.

Four answers compete: multiply the stat lines (`apart`), count the simulator's draws (`drawn`), and two mixtures that keep each line's exact spread (`matched`,
`linked`). The first two seasons choose. Limits set before the first run, on the last three seasons:

- forecast and actual rates within 1 point overall;
- within 3 points in every tenth of the scale with 1,000 or more questions;
- a better log loss than treating the legs as unrelated.

## Results, 2023-24 to 2025-26

**Counting draws won for every kind.** Log loss, lower is better:

| Question | Asked | Forecast | Happened | Largest gap, points | Log loss, unrelated | Log loss, draws | Shown |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| One stat of one player | 501,336 | 49.9% | 50.0% | 0.3 | 0.5915 | 0.5910 | yes |
| Two stats of one player | 62,667 | 24.9% | 24.9% | 0.9 | 0.4897 | 0.4818 | yes |
| Two teammates | 44,160 | 24.9% | 25.1% | 1.5 | 0.4928 | 0.4925 | yes |
| Two opponents | 22,080 | 24.9% | 24.4% | 1.7 | 0.4887 | 0.4876 | yes |
| Player's stat and that team wins | 62,667 | 25.0% | 25.1% | 3.3 | 0.4886 | 0.4868 | **no** |
| Player's stat and both teams' points | 62,667 | 24.3% | 23.6% | 1.9 | 0.4933 | 0.4917 | yes |
| Three players | 22,080 | 12.6% | 12.8% | 1.1 | 0.3354 | 0.3348 | yes |
| Five players | 22,080 | 3.1% | 3.2% | 0.9 | 0.1232 | 0.1229 | yes |
| Sum of a player's stats | 313,335 | 55.1% | 54.6% | 1.7 | 0.6067 | 0.6042 | yes |
| Fantasy points | 62,667 | 46.4% | 46.1% | 2.4 | 0.5837 | 0.5766 | yes |
| Fantasy points of two or three players | 66,240 | 27.5% | 28.1% | 1.0 | 0.5401 | 0.5364 | yes |

- **Links matter most inside one player.** Points and rebounds of one player rise together with minutes. Between different players the gain is small.
- **A player's stat with that team winning failed** (a gap of 3.3 points against a limit of 3), so the site does not offer it.
- Single stats counted in draws are as good as the lines themselves, so the page uses draws for everything and its numbers always agree with each other.

## What changed between runs

The first run had no "fewer than" questions, five-player questions, stacks or `linked`. Every kind passed, including the win question (2.7 points). The second
run added them. No limit changed. The live step uses 5,000 draws a game instead of 2,000, which only lowers counting noise (under 1 point).

## Limits

- Chances assume that every named player appears.
- Stacks of high-scoring nights were tested up to about the best 3 in 100. Rarer nights are untested.
- The simulator still links the two teams' scores too strongly (#795). Questions about two opponents passed all the same.
- Players under 12 projected minutes were not tested and are not offered.
