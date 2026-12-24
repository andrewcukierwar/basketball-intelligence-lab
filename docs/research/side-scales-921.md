# Offense and defense need different scales (#921)

**Original** method, **Experimental** result. Numbers: [side-scales-921.json](side-scales-921.json). Code: `bil.evaluation.side_scales`.

## Question

JALEN's ratings are further apart than what teams do. ADR-0118 shrank both sides by the same 0.86. Is that right for each side?

## Data

Daily ratings for 2018-19 to 2025-26, each from before the game it is compared with. No 2026-27 result and no outside rating is read. December 14, 2024 has no ratings and is left out.

## How much teams moved for each point of their players' ratings

| Measurement | Offense | Defense |
| --- | --- | --- |
| Teams over a season, adjusted for opponents and home court | 0.93 (0.84 to 1.02) | 0.85 (0.79 to 0.90) |
| Single possessions, both sides at once (± standard error by game) | 1.03 ± 0.02 | 0.85 ± 0.02 |

- Resampling whole seasons, offense needed the larger scale 88% of the time. On single possessions it did in each of the eight seasons.
- The two measurements agree on defense. They differ on offense, where 1 means no shrinking at all.

## Test on later seasons

Each season from 2019-20 to 2025-26 was scored with scales learned only on the seasons before it. Errors are averages over the seven seasons, in points per 100 possessions for offense and defense and points a game for net.

| Scales from | Offense error | Defense error | Net error | Share of game margins explained |
| --- | --- | --- | --- | --- |
| None (the model's own) | 1.28 | 1.40 | 1.77 | 21.4% |
| One scale, as in ADR-0118 | 1.34 | 1.36 | 1.68 | 21.4% |
| **Teams, one for each side** | **1.31** | **1.36** | **1.65** | **21.4%** |
| Possessions, one for each side | 1.29 | 1.36 | 1.65 | 21.3% |

In 2025-26 alone the net error was 1.93 with one scale, 1.84 with the chosen pair and 1.80 with the possession pair.

## Choice and limits

- The site uses the team slopes from all eight seasons: **0.93 and 0.85**. They had the lowest average net error, by a small margin over the possession slopes, and they are measured on what the ratings page is about: teams.
- The choice came after seeing these results, so the table is not a sealed test.
- The gain over one scale is small (1.68 to 1.65). The change matters more for how sides compare: one scale took too much from offense.
- The scale changes what is shown. It does not improve a forecast.

## This season so far, looked at after the choice

On Hoop Impact Bench's 353 games to December 22, the centered net error is 3.22 for the model's own ratings, 2.92 with one scale of 0.86 and 2.98 with the new pair. So the pair has not helped yet this season. It is two months of games, and no scale was changed because of it.

## Reproduce

```sh
uv run python -m bil.evaluation.side_scales --run NIGHT --shared shared.pkl --out side-scales.json
```
