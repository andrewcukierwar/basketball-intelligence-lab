# Chances of player stats, alone and together (#800)

**Experimental**, `retrospective_exposed`: earlier work used all these seasons. No betting lines or prices were used, so this says nothing about beating a
sportsbook.

## Question

#800 allows a probability on the site only if it is calibrated: of all things given a 30% chance, about 30% must happen. Are the chances the site gives good
enough, for each kind of question it accepts?

## Test

`bil.evaluation.m13_props` uses the published code. For every game of 2021-22 to 2025-26 it rebuilds the live pipeline's inputs (walk-forward), makes the 5,000
draws that the nightly `props` step would save, and asks `bil.site.props` random questions: at least or fewer than a number with a 3% to 97% chance, for players with 12 or
more projected minutes who played. Questions with several legs may name the same player twice or include the game's total, as on the page.

2021-22 and 2022-23 decide what to correct or leave out. Limits, set before the first run, on the last three seasons and for each kind:

- forecast and actual rates within 1 point overall;
- within 3 points in every tenth of the scale with 1,000 or more questions;
- where the page counts legs together, a better log loss than multiplying them.

## Results

2.2 million questions, 1.3 million of them in the later seasons. Forecast, rates and log losses are for 2023-24 to 2025-26. "Gap" is the largest in a tenth of the scale, in points.

| Question | Asked | Forecast | Happened | Gap, first two seasons | Gap, later | Log loss | If multiplied |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Assists | 62,093 | 50.0% | 50.0% | 1.0 | 0.7 | 0.5478 | – |
| Blocks (corrected) | 62,568 | 49.8% | 50.2% | 2.0 | 2.6 | 0.5650 | – |
| Fantasy points | 62,567 | 50.0% | 49.8% | 1.8 | 1.6 | 0.5394 | – |
| Threes | 59,640 | 50.0% | 50.2% | 1.6 | 1.5 | 0.5512 | – |
| Five legs, any mix | 37,443 | 3.1% | 3.1% | 0.2 | 0.7 | 0.1152 | 0.1157 |
| Four legs, any mix | 39,560 | 6.2% | 6.3% | 0.4 | 2.7 | 0.1978 | 0.1987 |
| Two opponents | 43,358 | 25.1% | 24.7% | 0.9 | 1.9 | 0.4648 | – |
| Points + assists | 62,195 | 50.0% | 50.0% | 1.6 | 1.6 | 0.5345 | – |
| Fouls (corrected) | 62,583 | 50.0% | 50.1% | 1.6 | 0.7 | 0.5292 | – |
| A player's stat and both teams' points | 61,976 | 25.0% | 25.0% | 1.5 | 1.5 | 0.4573 | 0.4577 |
| Points + rebounds | 62,125 | 50.0% | 49.8% | 1.8 | 1.1 | 0.5355 | – |
| Points + rebounds + assists | 62,105 | 50.0% | 49.8% | 2.7 | 1.8 | 0.5419 | – |
| Points | 62,160 | 50.0% | 50.3% | 1.4 | 1.3 | 0.5286 | – |
| Rebounds | 61,578 | 50.0% | 49.6% | 1.3 | 1.0 | 0.5243 | – |
| Two stats of one player | 123,196 | 25.1% | 25.0% | 1.0 | 1.2 | 0.4558 | 0.4665 |
| Fantasy points of three players | 44,160 | 50.0% | 49.4% | 1.1 | 1.8 | 0.4203 | – |
| Fantasy points of two players | 44,160 | 50.3% | 49.6% | 1.4 | 1.6 | 0.4236 | – |
| Steals | 62,667 | 50.1% | 49.8% | 1.7 | 1.3 | 0.6302 | – |
| Steals + blocks | 62,661 | 50.0% | 49.9% | 0.9 | 1.2 | 0.5872 | – |
| Two teammates | 86,759 | 24.9% | 24.8% | 3.2 | 1.6 | 0.4621 | – |
| Three legs, any mix | 41,291 | 12.5% | 12.5% | 2.7 | 1.3 | 0.3134 | 0.3139 |
| Both teams' points | 14,682 | 50.2% | 50.6% | 2.3 | 1.5 | 0.5232 | – |
| Turnovers | 62,611 | 50.0% | 50.3% | 1.0 | 1.5 | 0.5802 | – |

**Every kind passes on the later seasons**, so all are offered. Two teammates missed the limit in the first two seasons (3.2 points in one tenth), and passed later.

## What the first two seasons changed

- **Blocks and fouls are corrected.** Uncorrected they missed the limit there (3.4 and 3.6 points). Two numbers per stat, fitted on those seasons, shift the chance of
  reaching each number. The later gaps fell from 3.2 to 2.6 points for blocks and from 2.5 to 0.7 for fouls.
- **Different players are multiplied, not linked.** Counting two opponents or a stack together forecast slightly worse than multiplying, and two teammates only 0.0001
  better. The simulator does link players, but nothing here shows that the link is right. Within one player, and between a player and the game's
  total, counting together is better, so that stays. Given the total, players are unrelated.

Rebounds + assists is not offered either, but that choice came from an earlier run and from the later seasons.

## Earlier runs

This is the seventh run. The first three tested stand-ins for the shipped code. An independent review found that they pooled all stats, which hid blocks (10.9% happened against
a forecast of 7.8%) and rebounds + assists (1.0 points too high on average in 2023-24 to 2025-26), and that the page accepted questions they never asked. They also led to refusing a player's stat together
with that team's win (3.3 points off). Their claim that linking different players helps did not survive the fuller test. The fourth run asked the shipped code and led to the changes above.
The fifth run had two errors a second review found: a player's stat with the game's total was not conditioned on that player appearing, and stacks were ordered differently from the site. Fixing them moved no result by more than 0.0001 in log loss.
The seventh counts the game's total only over the games in which the named player appears, as the page does. It changed no verdict.
The size limits never changed. The third limit now applies only where something is counted together, because multiplying cannot beat itself.

## Limits

- The later seasons had been seen in the earlier runs. They are a check, not fresh evidence; only live games can give that.
- Chances assume that every named player appears.
- Tenths with 100 to 999 questions were up to 8.7 points off. Smaller ones say nothing.
- The limits pool "at least" and "fewer than", whose errors can cancel. Counted as "at least" only, one single stat goes over 3 points: points + rebounds + assists, where numbers given an 85% chance were reached 82% of the time.
- **Links between different players are not delivered.** #800 asked for them for tournament line-ups. They did not pass, so they are withheld until a simulator's links do.
- With 230 or so tenths in the table, a few gaps near 3 points are expected by luck alone, and a small real error could hide there.
- Players under 12 projected minutes were not tested and are not offered.
