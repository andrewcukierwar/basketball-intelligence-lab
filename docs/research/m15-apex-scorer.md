# How the APEX trial will be scored, and what it can show (#1008)

**Original** scorer. The numbers below are a **retrospective rehearsal** on exposed games. No game of the registered window (January 1 to April 11, 2027) has been read, and nothing is enrolled.

## The registered trial will almost surely end "inconclusive"

The primary test asks whether the 50/50 blend of APEX H2 and JALEN v1 beats JALEN v1 at T−30. To pass, its margin RMSE must be at least 1% lower, which is about 0.13 points.

| Past regular seasons | Games | Blend minus JALEN v1 | 95% interval |
|---|---:|---:|---:|
| 2021–22 to 2023–24 | 3,690 | −0.018 | −0.045 to +0.008 |
| 2021–22 to 2025–26 | 6,140 | −0.033 | −0.055 to −0.011 |

| True gain in points | Margin gates | All registered gates |
|---:|---:|---:|
| 0.033 (as seen in 2021–26) | 0.1% | under 0.1% |
| 0.05 | 0.4% | 0.3% |
| 0.10 | 14% | 10% |
| 0.15 | 69% | 51% |
| 0.20 | 98% | 68% |

These are chances of passing in 15 weeks (about 740 games), from 20,000 trials made of whole weeks drawn from 2021–26. The seasons through 2023–24 alone give the same picture. The standard error is about 0.032 points, as large as the gain itself. Half of the blend is the control, so the two forecasts are close by construction.

The safeguards cap the chance even for a large gain. The limit of 0.02 on the home-win bias alone is missed by chance in about 22% of such trials.

The larger gains assume that the two forecasts stay as close as they were, and that the win probabilities do not improve with the margins. The second assumption makes the last column somewhat pessimistic.

**Decision for the maintainer before the first enrolled tip (January 1, 17:00 ET):** keep the gate and accept that a pass is not to be expected, or register another primary question. This run changes neither the protocol nor its threshold. An "inconclusive" result must not be read as "no gain".

## What the scorer does

`bil.evaluation.apex_scorer` was written before the window opens.

- **`trial`** takes the signed receipts that `apex_admission` admits and records each one with its digest. It needs the signed enrollment freeze and scores exactly the schedule that freeze pinned. It refuses before the window has closed, without a written adoption of the receipt rule dated before the first tip, or when a game has neither a final nor a written reason. The freeze check compares the pinned code too, so run it from a checkout where those files are unchanged.
- **`rehearsal`** runs the same scoring on an archived replay and refuses any game of the window.
- Thresholds come from the registered protocol. The paired scoring and bootstrap are those of the M12 protocol; its count of 20 weeks is replaced by the 13 registered here.
- Only blend against JALEN v1 at T−30 decides. It also reports H2 alone, T−0, the change from T−30 to T−0 on the same games, months, totals and calibration.
- Lines come from a separate file of one book, with open, T−30 and close kept apart and missing quotes counted. A quote seen at another time than its clock counts as missing. Lines have no weight.

```sh
.venv/bin/python -m bil.evaluation.apex_scorer rehearsal --start 2021-10-01 --end 2026-06-30 \
  --forecasts artifacts/apex-upstream/2026-12-27/refresh-20261227T160806Z-replay/apex_v3_forecasts_2027.parquet \
  --out NEW.json
```

The rehearsal gives the same figures as the [historical report](m15-historical-market.md): 6,140 paired games and a totals RMSE of 18.179.

## Gaps in the registered trial

Scoring in April verifies the enrollment against the baseline and re-pin folders at the absolute paths saved in its manifest. Keep those folders where they are until then.

1. **Totals have no control.** The protocol registers `m12_totals_full`, but no job seals its forecasts. Without them, the totals claim cannot be scored.
2. **No daily run.** Nothing seals the APEX arms at T−30 or T−0. Each missed day costs coverage, and 95% of 725 games are needed.
3. **The receipt rule** for games with several receipts is not adopted ([handoff](../agent-runs/2026-12-28-m15-receipt-admission.md)).
