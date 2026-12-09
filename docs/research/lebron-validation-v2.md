# LEBRON v2 chronological validation (#392)

#392 combined three fixes that #381 and #382 validated on development data, froze the result as LEBRON v2, and ran #318's full outer validation on it, with v1 refit beside it. The three fixes:
- a fixed α
- a recent possession level
- model-row p̂

The code is `bil.models.lebron.validation` at the frozen commit. The results are in [lebron-validation-v2.json](lebron-validation-v2.json) and the freeze record in [lebron-freeze-v2.json](lebron-freeze-v2.json). The v1 records ([lebron-freeze.json](lebron-freeze.json), [lebron-validation-v1.json](lebron-validation-v1.json), [lebron-validation.md](lebron-validation.md)) are unchanged.

**Evidence class.** **Experimental.** Everything was selected before 2023-07-01. The outer seasons are not untouched for v2:
- Gold 2023–25 was previously inspected, and Silver 2025–26 is development-exposed (ADR-0051).
- v2's changes were proposed after v1's 2023–26 results had been seen (#318, #381, #382).
- `lebron-classic` also inherits external constants (boxPIPM, S7 X) fit on overlapping seasons.
- The `lebron-rapm-v3` build wrote 2023+ as-of rows, and `lebron-rapm-v3.json` (commit `c2e06df`) recorded their descriptive summaries before the freeze, as v1 did. No outcome was scored on them before the freeze.

No LEBRON value or EPM output was read or fit before the freeze.

## Design

| Item | Value |
| --- | --- |
| v2 (`<config>_A`) | Luck variant A with model-row p̂ offense (`lebron-luck-v4`) and team defense; padding (ii) of `lebron-box-prior-v3`; fixed α = 3,000; level `recent:30` (`classic`) or `recent:90` (`2026`). These are `rapm.select`'s choices; see [lebron-rapm.md](lebron-rapm.md). |
| v1 (`<config>_v1`) | Box-log p̂, α = λ·Σw/2 with #317's λ (0.1, 0.025), window level. It is refit in the same run, so every v1 → v2 difference is paired on the same possessions and games. |
| One change undone | `_scaled_penalty` (v1's penalty), `_window_level` (v1's level), `_box_phat` (v1's p̂) |
| Ablations | #318's ablations, applied to v2. The zero-prior arm uses its own selected fixed α (`classic` 3,000, `2026` 1,000). The other-window arm uses that window's α and level. |
| Development gate (before the freeze) | v2 − v1 possession MSE, with game-clustered 95% intervals below 0 for `classic` (overall and days 0–14) and `2026` (overall), on all development folds and on the held-out 2020–23 seasons. **Passed** ([lebron-rapm.md](lebron-rapm.md)). |
| Freeze | `lebron-freeze-v2.json`, committed at `578e3ea` from code commit `c2e06df` before any 2023+ scoring. At HEAD, `check_freeze` reports no drift in any of the 21 dependency hashes. |
| Pinned inputs | `lebron-luck-v4`, `lebron-box-prior-v3`, `lebron-box-prior-hard-v1`, `lebron-rapm-v3` (manifest `c8f72172…`), and DARKO's archive (`b3cf2c9c…`, rerun in process and matched) |
| Heads | Daily margin heads (a, b, σ) for v2 and v1, fit on 2021–23 development games. The refit v1 heads equal the v1 freeze's to 1e-12. |
| Cross-check | The runner's ratings and levels equal the published `lebron-rapm-v3` as-of rows to 5e-9 (5,657 player-games, 2021–23) |
| Scoring | DARKO's exact scored possessions and games. Gold: 418,479 possessions (36,367 in days 0–14). Silver: 210,318 (18,708). |

**v1 reproduction.** The refit v1 arms reproduce #318's published possession MSE exactly in both periods and both configurations, with a difference of 0.0000. The v1 → v2 table below is therefore a like-for-like comparison.

## v1 → v2

Possession MSE (×100 points; lower is better) and team-game margin metrics. Differences are v2 − v1 with game-clustered 95% intervals. **Bold** means the interval excludes 0.

**Possession MSE**

| | Gold v1 | Gold v2 | v2 − v1 | Silver v1 | Silver v2 | v2 − v1 |
| --- | --- | --- | --- | --- | --- | --- |
| `classic` | 14,296.21 | 14,293.38 | **−2.83 [−3.87, −1.71]** | 14,322.46 | 14,319.92 | **−2.55 [−4.30, −0.99]** |
| `2026` | 14,290.37 | 14,289.08 | **−1.29 [−2.04, −0.51]** | 14,319.38 | 14,318.26 | **−1.12 [−1.63, −0.64]** |
| `classic`, days 0–14 | 14,235.56 | 14,224.29 | **−11.27 [−19.29, −3.11]** | 14,355.59 | 14,339.98 | **−15.60 [−30.73, −1.58]** |
| `2026`, days 0–14 | 14,198.87 | 14,201.46 | +2.60 [+1.11, +4.07] **worse** | 14,327.08 | 14,327.07 | −0.01 [−0.73, +0.77] |

**Contribution of each change (v2 minus v2 with that change undone)**

| Change | Gold `classic` | Gold `2026` | Silver `classic` | Silver `2026` |
| --- | --- | --- | --- | --- |
| Fixed α | **−1.50 [−2.47, −0.45]** | **−0.55 [−0.79, −0.30]** | **−1.99 [−3.64, −0.53]** | **−0.64 [−1.03, −0.25]** |
| Recent level | **−1.43 [−1.96, −0.91]** | −0.59 [−1.30, +0.14] | −0.28 [−0.62, +0.06] | **−0.42 [−0.69, −0.15]** |
| Model-row p̂ | −0.04 [−0.13, +0.05] | **−0.09 [−0.18, −0.01]** | −0.04 [−0.17, +0.09] | −0.06 [−0.19, +0.07] |

**Team-game margins** (Gold 2,455 games in 50 weeks, Silver 1,225 in 25). RMSE and log-loss; v2 − v1 with game-clustered intervals, and week-clustered intervals where they differ in verdict.

| Arm and head | Gold RMSE v1 → v2 | Δ RMSE | Gold log-loss v1 → v2 | Δ log-loss |
| --- | --- | --- | --- | --- |
| `classic`, own head | 14.141 → 14.057 | **−0.084 [−0.135, −0.029]** | 0.6127 → 0.6092 | **−0.0035 [−0.0064, −0.0005]** |
| `classic`, ei39 head | 14.128 → 14.054 | **−0.074 [−0.126, −0.020]** | 0.6114 → 0.6088 | −0.0026 [−0.0056, +0.0004] |
| `2026`, own head | 13.974 → 13.962 | **−0.012 [−0.024, −0.001]** (week: [−0.023, +0.000]) | 0.6035 → 0.6029 | −0.0005 [−0.0011, +0.0001] |
| `2026`, ei39 head | 14.066 → 14.027 | **−0.039 [−0.054, −0.024]** | 0.6089 → 0.6070 | **−0.0019 [−0.0026, −0.0011]** |

| Arm and head | Silver RMSE v1 → v2 | Δ RMSE | Silver log-loss v1 → v2 | Δ log-loss |
| --- | --- | --- | --- | --- |
| `classic`, own head | 14.692 → 14.603 | **−0.088 [−0.176, −0.007]** (week: [−0.227, +0.012]) | 0.6009 → 0.5986 | −0.0023 [−0.0069, +0.0021] |
| `classic`, ei39 head | 14.665 → 14.594 | −0.071 [−0.159, +0.007] | 0.5990 → 0.5981 | −0.0009 [−0.0058, +0.0036] |
| `2026`, own head | 14.626 → 14.614 | −0.013 [−0.028, +0.003] | 0.6042 → 0.6038 | −0.0003 [−0.0011, +0.0005] |
| `2026`, ei39 head | 14.725 → 14.682 | **−0.043 [−0.063, −0.021]** | 0.6085 → 0.6069 | **−0.0016 [−0.0027, −0.0005]** |

The JSON holds accuracy, Brier score and calibration bins for every arm, along with each arm's contrasts with DARKO DPM, `ei_daily`, `team_daily` and home-court advantage (`hca`).

**#376 context caveat.** LEBRON (v1 and v2) predicts possessions as level + ΣO − ΣD, with no pre-possession context. DARKO and `ei_daily` add BIL's 8-feature `home_score_time` context. #376 attributes roughly 86–100% of the ~+35 possession-MSE gap to those comparators to that missing context. LEBRON's possession MSE against DARKO or EI is therefore not a like-for-like comparison of player ratings (v2 `classic` +37.2 and `2026` +32.9 against DARKO DPM in Gold). The v1 → v2 contrasts are unaffected: both arms omit context identically and are scored on the same possessions. Team-game margins, where home court is calibrated, are the fairer cross-model view. There, v2 `2026` with its own head has RMSE 13.962 in Gold against DARKO DPM's 14.061, and v2 `classic` has 14.603 in Silver against DARKO's 14.729.

## Early-season health (outer as-of rows of `lebron-rapm-v3`)

This measures `classic_A`'s movement from its centered box prior, among players with possessions in the window. "Day" counts from the season's first game.

| Season | Days 1–7: max \|movement\| | RMS day 3 | RMS day 14 | RMS day 150 | Passed |
| --- | --- | --- | --- | --- | --- |
| 2023–24 | 1.04 | 0.25 | 0.49 | 1.01 | yes |
| 2024–25 | 1.12 | 0.22 | 0.54 | 1.03 | yes |
| 2025–26 | 1.51 | 0.28 | 0.54 | 1.12 | yes |

v1's opening-week swings of ±11–27 points per 100 are gone: every day 1–7 movement is below 2.0, and movement grows with the evidence. The RMS for days 14 and 150 uses the first game date on or after each day (day 15 in 2023–24 and 2024–25).

## Ablations (v2, possession MSE, ablation − v2)

| Ablation | Gold `classic` | Gold `2026` | Silver `classic` | Silver `2026` |
| --- | --- | --- | --- | --- |
| Luck B (offense rule both sides) | −0.11 [−0.71, +0.46] | −0.19 [−0.79, +0.37] | −0.51 [−1.24, +0.21] | −0.25 [−1.01, +0.45] |
| Luck C (shooter-padded) | +0.44 [−0.24, +1.10] | +0.59 [−0.06, +1.24] | −0.15 [−1.05, +0.66] | +0.10 [−0.78, +0.93] |
| Luck N (unadjusted) | **+1.60 [+0.22, +2.97]** | +0.50 [−0.76, +1.73] | +1.32 [−0.63, +3.37] | −0.22 [−2.04, +1.57] |
| Padding (i) | +0.30 [−0.51, +1.08] | **−0.47 [−0.66, −0.26]** | +1.15 [−0.15, +2.44] | **−0.35 [−0.63, −0.05]** |
| Padding (iii) | **+1.09 [+0.10, +2.04]** | **−0.35 [−0.63, −0.06]** | **+1.58 [+0.14, +3.09]** | −0.35 [−0.75, +0.06] |
| Padding (iv) | **+21.17 [+16.20, +26.72]** | −0.32 [−1.52, +0.99] | **+24.98 [+18.72, +31.51]** | +1.04 [−0.70, +2.92] |
| Hard roles | **−0.61 [−1.14, −0.08]** | **−0.17 [−0.31, −0.03]** | +0.46 [−0.25, +1.21] | −0.04 [−0.23, +0.16] |
| No re-centering | −0.19 [−0.89, +0.54] | −0.03 [−0.07, +0.01] | +0.51 [−0.09, +1.34] | +0.00 [−0.03, +0.04] |
| BPM-style team adjustment | **+4.62 [+2.73, +6.47]** | +0.42 [−0.60, +1.38] | **+4.01 [+1.58, +6.67]** | +0.98 [−0.43, +2.44] |
| Zero prior | **+5.86 [+3.14, +8.54]** | **+1.50 [+0.48, +2.53]** | **+11.65 [+7.72, +15.55]** | **+3.29 [+1.56, +4.98]** |
| Other window | **−4.68 [−6.18, −3.09]** | **+3.03 [+1.60, +4.44]** | **−4.03 [−6.11, −1.92]** | **+3.81 [+1.88, +5.65]** |
| Box prior only | **+6.63 [+4.75, +8.55]** | **+13.78 [+11.45, +16.05]** | **+6.03 [+3.43, +8.61]** | **+14.49 [+10.91, +17.92]** |

The ablation pattern mostly matches v1's. `classic` still forecasts better with the 10-year decay window, and for `2026` role padding (ii) still trails (i) and (iii). That second point is #318's and #382's finding, and v2 does not change the box prior.

## Next-season RAPM and stability

**Next-season prediction.** Season-end ratings against season s+1's independent zero-prior RAPM label (v1's label, unchanged), for players with 250+ label possessions per side. The table shows r_total / weighted RMSE.

| Pair | `classic` v1 | `classic` v2 | `2026` v1 | `2026` v2 |
| --- | --- | --- | --- | --- |
| 2022→23 | 0.416 / 2.725 | 0.408 / 2.638 | 0.449 / 1.740 | 0.444 / 1.814 |
| 2023→24 | 0.391 / 2.805 | 0.416 / 2.749 | 0.444 / 1.790 | 0.449 / 1.857 |
| 2024→25 | 0.418 / 2.541 | 0.441 / 2.549 | 0.469 / 1.701 | 0.473 / 1.774 |

`classic` v2 correlates better in two of three pairs and has lower RMSE in two. `2026` v2 correlates about the same (−0.005 to +0.005) but has higher weighted RMSE in all three pairs (+0.07). With a fixed α, a full season's data moves season-end ratings further from the prior than v1's λ·n/2 does (#381's day-150 table), which widens their spread.

**Year-to-year stability.** Correlation of season totals for players with 2,000+ possessions in both seasons (descriptive / as-of season-end):

| Pair | `classic` v1 | `classic` v2 | `2026` v1 | `2026` v2 |
| --- | --- | --- | --- | --- |
| 2022→23 | 0.841 / 0.843 | 0.763 / 0.768 | 0.863 / 0.860 | 0.849 / 0.845 |
| 2023→24 | 0.840 / 0.842 | 0.773 / 0.780 | 0.874 / 0.882 | 0.866 / 0.872 |
| 2024→25 | 0.794 / 0.802 | 0.726 / 0.747 | 0.857 / 0.866 | 0.852 / 0.860 |

v2 `classic` is less stable from year to year (about −0.07). A full season under α = 3,000 shrinks less toward the box prior than v1's α = 0.1·n/2 (about 12,000 for a full season), so more of the single-season noise remains. Stability is descriptive, not a forecast metric. `2026` is nearly unchanged.

## Agreement with published LEBRON (post-freeze diagnostic)

[lebron-agreement-v2.json](lebron-agreement-v2.json) has the full results. This is a diagnostic only, run after the freeze; agreement is not evidence of accuracy, and nothing feeds back. The table shows pooled unweighted Pearson r of totals (the JSON `pearson` field; the key `la_rapm_vs_317` is a legacy name for the v2 LA-RAPM comparison), with v1 from [lebron-agreement-v1.json](lebron-agreement-v1.json).

| Comparison | `classic` v1 | `classic` v2 | `2026` v1 | `2026` v2 |
| --- | --- | --- | --- | --- |
| Current `/data/` files | 0.918 | 0.916 | 0.890 | 0.880 |
| As published (season-end snapshots) | 0.931 | 0.950 | 0.916 | 0.908 |
| Published LA-RAPM vs our ratings (2020–22) | 0.486 | 0.582 | 0.613 | 0.624 |
| Published LA-RAPM vs our zero-prior ridge (like-for-like) | 0.719 | 0.726 | 0.650 | 0.643 |

## Conclusions

- **The development gate passed, and the outer results agree.** v2 beats v1 on possession MSE in Gold and Silver for both configurations, every interval below 0: −2.8 and −2.5 for `classic`, −1.3 and −1.1 for `2026`.
  - Fixed α carries most of the gain and is better in all four cells.
  - The recent level helps `classic` in Gold and `2026` in Silver, and is inconclusive in the other two cells.
  - Model-row p̂ is small: −0.04 to −0.09, significant only for `2026` in Gold.
- **Team-game margins improve or hold.** Every v2 − v1 RMSE and log-loss delta is negative. Six of eight RMSE deltas and three of eight log-loss deltas have game-clustered intervals below 0. None is significantly worse.
- **The opening-week blow-ups are gone.** `classic` early-season possession MSE improves by 11–16 points, and the health check passes in all three outer seasons.
- **Negative slices, reported in full:**
  - `2026` in days 0–14 is worse in Gold: +2.60 [+1.11, +4.07]. It is level in Silver. The development gate showed the same pattern (+2.1 development, +3.5 test).
  - `2026` next-season weighted RMSE is higher by about 0.07 in every pair.
  - `classic` year-to-year stability is about 0.07 lower.
  - Agreement with the current published `2026` values is slightly lower (0.880 against 0.890). Agreement is not a target.
- **Falsification.** The #392 package did not fail: it improves outer Gold and Silver possession MSE, and the improvement holds in team-game margins with no significantly worse cell. The caveats are the negative slices above, and that the outer seasons are not untouched for v2.
- **For M11.** `lebron-classic` and `lebron-2026` enter M11 as v2 (`lebron-rapm-v3`, freeze `lebron-freeze-v2.json`). Possession comparisons with context-equipped models need #376's matched-context views.

## Reproduction

```sh
uv run python -m bil.models.lebron.luck --data data --out data/processed/lebron-luck-v4
uv run python -m bil.models.lebron.rapm --out data/processed/lebron-rapm-v3 --summary docs/research/lebron-rapm-v3.json
uv run python -m bil.models.lebron.validation freeze            # from a clean src/ tree; commit the record
uv run python -m bil.models.lebron.validation evaluate --out data/processed/lebron-validation-v2 \
    --summary docs/research/lebron-validation-v2.json
uv run python -m bil.models.lebron.agreement --rapm data/processed/lebron-rapm-v3 \
    --summary docs/research/lebron-agreement-v2.json
```

| Step | Runtime (maintainer's Mac mini) |
| --- | --- |
| Luck v4 | About 7 minutes |
| RAPM v3 (selection and gate 365 s, as-of 4,508 s) | About 82 minutes |
| Freeze | About 7 minutes |
| Evaluate | 1,930 s (32 minutes), including DARKO's rerun |
| Agreement | A few minutes |

## Follow-ups (#395)

[lebron-v2-followups.md](lebron-v2-followups.md) has two development-only checks:
- A season-start blend for the `2026` level (`start:90:10000`) passes its preregistered rule and removes the days 0–14 regression against v1. Adopting it needs a v3 freeze; v2 remains the reference until then.
- A smoothing-only box prior was not promoted.
