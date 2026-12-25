# Per-game hustle does not improve v10's margins (#946)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** 2026-12-25 · [Protocol](hustle-margin-946-protocol.md), written before scoring · Code: `bil.evaluation.hustle_margin_946`

**Neither arm passes, so v10 stays as it is.** RMSE change against v10, with 95% intervals:

| Arm | Judging, 2019-20 to 2022-23 (4,599 games) | Later, 2023-24 to 2025-26 (3,680 games) |
| --- | --- | --- |
| `five` | +0.006 [−0.008, 0.020] | +0.001 [−0.016, 0.017] |
| `one` | +0.010 [0.002, 0.018] | −0.001 [−0.004, 0.002] |

- **The ratings themselves work.** The correlation between a player's rating and their rate in the next game (20 minutes or more) is 0.72 for screen assists, 0.65 for contested shots, 0.57 for box outs, 0.38 for deflections and 0.16 for loose balls.
  They predict future hustle, but neither combination improved v10's margins.
- **Coefficients** (2018-19 to 2022-23, points per event above average, with standard errors): contested shots 0.07 ± 0.06, deflections −0.19 ± 0.18, loose balls −0.13 ± 0.54, screen assists −0.42 ± 0.17, box outs 0.24 ± 0.13.
  This is exploratory: the errors ignore that games of a week go together. Only screen assists stand out, with v10 rating teams of screeners slightly too high. It did not carry over to a gain in either period, so it is a lead at most.
- **The rule** needs the upper 99% bound of the judging seasons below zero; it is +0.025 for `five` and +0.021 for `one`.
- 55 changes have now been tried on v10's margins.

**Use of the data:** describing players, on the site or elsewhere, and as inputs for a future player rating. Counting rules changed over the years, so compare within a season.

```sh
python -m bil.evaluation.hustle_margin_946 --hustle data/processed/boxscore-tracking-672/mirror-v3/player_game.parquet \
  --known 937/run1/lead-30.pkl --minutes 937/run1/lead-30.pkl --shared shared.pkl
```

Results: `946/hustle-margin-r1.json` in the private output folder.
