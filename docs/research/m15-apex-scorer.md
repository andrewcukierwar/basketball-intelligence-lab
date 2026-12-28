# How the APEX trial will be scored, and what it can show (#1008)

**Original** scorer. The numbers below are a **retrospective rehearsal** on exposed games. No game of the registered window (January 1 to April 11, 2027) has been read, and nothing is enrolled.

## The decision rule (version 2)

The maintainer replaced the first rule on December 28, 2026 (ADR-0146). It asked for an RMSE at least 1% lower, about 0.13 points. For the gain seen in 2021–26, that passes in 0.1% of trials of this length.

Two arms are registered at T−30, both against JALEN v1 on the same games. An arm passes when all of this holds:

| | 50/50 blend | APEX H2 alone |
|---|---:|---:|
| RMSE difference | below 0 | below 0 |
| Upper end of its 95% interval | below 0.05 points | below 0.10 points |
| Upper end of the 95% interval of the log-loss difference | below 0.005 | below 0.010 |
| Mean margin error | at most 1.0 | at most 1.0 |

H2 counts only if the blend passed first, so the two tests do not raise the chance of a false claim. H2 is half of the blend, so a given difference between the two models is twice as large for H2 alone. Its margins are doubled for that reason. A trial also needs 13 weeks and 500 paired games. Coverage below 95% is a warning (ADR-0145).

The home-win bias is reported and has no gate. The old limit of 0.02 is missed by chance in 22% of such trials for the blend and 30% for H2. The mean margin error keeps its limit of 1.0, which costs 6% and 10%.

### What a pass means

A pass says that the arm did better in this trial and that a loss larger than the margin is unlikely. It does **not** say that the arm is better beyond chance. The scorer reports that separately (`better_beyond_chance`).

| Past regular seasons | Games | Blend minus JALEN v1 | H2 minus JALEN v1 |
|---|---:|---:|---:|
| 2021–22 to 2023–24 | 3,690 | −0.018 (−0.045 to +0.008) | +0.009 (−0.044 to +0.063) |
| 2021–22 to 2025–26 | 6,140 | −0.033 (−0.055 to −0.011) | −0.016 (−0.059 to +0.028) |

| True RMSE gain in points | Blend passes | H2 passes its own gates |
|---:|---:|---:|
| −0.10 (worse) | under 0.1% | 1% |
| −0.05 (worse) | 1% | 8% |
| 0 | 33% | 30% |
| 0.016 (H2 in 2021–26) | | 39% |
| 0.033 (blend in 2021–26) | 69% | |
| 0.05 | 82% | 58% |
| 0.10 | 94% | 78% |

An arm that is exactly as good as JALEN v1 passes about one time in three. That is the price of a rule that a small gain can meet in one half season. The margins were set from these past seasons, before any game of the window.

The chances come from 20,000 trials of 15 weeks (about 740 games), made of whole weeks drawn from 2021–26. The standard error of the RMSE difference is 0.032 points for the blend and 0.065 for H2. The seasons through 2023–24 alone give similar chances: 36% at no gain and 88% at 0.05 for the blend.

## What the scorer does

`bil.evaluation.apex_scorer` was written before the window opens.

- **`trial`** takes the signed receipts that `apex_admission` admits and records each one with its digest. It needs the signed enrollment freeze and scores exactly the schedule that freeze pinned. It refuses before the window has closed, without a written adoption of the receipt rule dated before the first tip, or when a game has neither a final nor a written reason. The freeze check compares the pinned code too, so run it from a checkout where those files are unchanged.
- **`rehearsal`** runs the same scoring on an archived replay and refuses any game of the window.
- Thresholds come from the registered protocol. The paired scoring and bootstrap are those of the M12 protocol; its count of 20 weeks is replaced by the 13 registered here.
- The blend and then H2 decide, both against JALEN v1 at T−30. It also reports T−0, the change from T−30 to T−0 on the same games, months, totals and calibration.
- Lines come from a separate file of one book, with open, T−30 and close kept apart and missing quotes counted. A quote seen at another time than its clock counts as missing. Lines have no weight.

```sh
.venv/bin/python -m bil.evaluation.apex_scorer rehearsal --start 2021-10-01 --end 2026-06-30 \
  --forecasts artifacts/apex-upstream/2026-12-27/refresh-20261227T160806Z-replay/apex_v3_forecasts_2027.parquet \
  --out NEW.json
```

The rehearsal gives the same figures as the [historical report](m15-historical-market.md): 6,140 paired games and a totals RMSE of 18.179.

## Gaps in the registered trial

Scoring in April verifies the enrollment against the baseline and re-pin folders at the absolute paths saved in its manifest. Keep those folders where they are until then.

1. **The receipt rule** for games with several receipts is not adopted in writing yet ([handoff](../agent-runs/2026-12-28-m15-receipt-admission.md)).

The two other gaps are closed. The [daily job](apex-upstream-daily.md#the-daily-job) seals both APEX arms, and each T−30 receipt also holds the live runner's own total as `m12_totals_full`.
