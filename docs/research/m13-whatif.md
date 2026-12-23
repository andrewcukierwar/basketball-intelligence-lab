# Does the what-if tool give the model's own forecasts? (#798)

**Inferred:** this checks a repeat of a frozen model. It says nothing new about how good that model is.

## Question

The site answers "what if this player sits?" with a short piece of arithmetic (`bil.site.scenario`) on numbers that the nightly run saves. Does it
give what the whole model gives when the injury report really changes?

## Test

`bil.evaluation.m13_whatif_parity` took the real build of December 22, 2026 (three games). In each of six rounds it gave three random players per team a new
random status: out, doubtful, questionable, probable, available or none. The players came from the ten most likely to play, plus everyone listed or just
back. It then rebuilt minutes, margins, probabilities and totals with the real code, and asked the tool the same question.

## Result

| | Largest difference in 18 games |
| --- | ---: |
| Any player's minutes | 7e-15 |
| Margin | 6e-15 |
| Win probability | 2e-16 |
| Total points | 1e-13 |

The changes moved margins by up to 6.1 points, so agreement is not for lack of change. The command fails above 0.000001.

## What went wrong first

- One game of nine was off by 0.9 points. A traded player was offered on both teams, so one change counted twice. The tool now offers only players whom the
  model itself would consider.
- An independent review found that the nightly check could not fail: it worked out the fixed part of each forecast from the tool's own numbers. It
  now takes the fixed part from the real head's inputs and compares every moving input.
- The review also found that players just back from injury were missing, and that a loose minute limit could raise a player's minutes. Both are fixed and tested.

## Limits

- Minute limits are ours. The model has no such input, so there is nothing to compare them with, and no past data has tested them.
- For a team that has not sent its report, the model uses an older minutes rule. The tool treats it as having nobody listed, so its starting point can differ
  from the published forecast. The page says so.
- Ranges keep their width after a change, and player stat lines do not change.
