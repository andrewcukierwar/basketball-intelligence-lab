# BIL-Joint Context (#868): a small improvement in game forecasts

**Original** model, **Experimental** result. `retrospective_exposed`, `prospective_claim: false`.
[Protocol](m12-bil-joint-context-protocol.md) · [DEV](m12-bil-joint-context-dev.json) ·
[Stress](m12-bil-joint-context-stress.json) · [Close](m12-bil-joint-context-close.json)

**`joint_context` beat [#863's `joint`](m12-bil-joint.md) under the locked rule.**
On 3,680 Stress games, margin RMSE fell by 0.0216 points (95% paired week interval
−0.0371 to −0.0071) and win log loss fell by 0.00079. Both improved in each of the
three seasons. The gain is small, about 0.16% of RMSE. Recommend this version for
consideration at the freeze, **not** a live switch. Keep `joint` as the comparison.

## What changed

The player model did not change. Every daily offense, defense, net rating and standard
error remains #863's. After its T−30 game forecast, give a team a little more credit
when a win could materially improve its playoff seed, and a little less when projected
minutes go to players with uncertain ratings or unusually large roles. Adjust win odds
in the same direction. In development, the typical (median absolute) change was 0.16
points; 280 of 5,829 games moved by at least one point.

The [protocol](m12-bil-joint-context-protocol.md) gives the formula, approximations,
failed alternatives and individual DEV effects. A standings proxy is not a measure of
intent. An association with player uncertainty is not proof that uncertainty hurts teams.
There was no second Stress run to choose or attribute the gain to individual terms.

## Home margin including overtime

Lower is better. Differences are Context minus `joint`. Intervals resample Monday weeks
10,000 times, seed 535. Only the pooled **Stress** row decided the comparison.

| Period | Games | v10 | `joint` | `joint_context` | RMSE difference [95%] | Log loss difference |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| DEV, 2021–23 | 2,460 | 12.9532 | 12.9744 | 12.9699 | −0.0045 [−0.0230, +0.0112] | +0.00006 |
| Design, 2018–23 | 5,829 | 13.0546 | 13.0731 | 13.0600 | −0.0131 [−0.0230, −0.0039] | −0.00044 |
| 2023–24 | 1,230 | 13.6007 | 13.5883 | 13.5756 | −0.0127 [−0.0370, +0.0105] | −0.00036 |
| 2024–25 | 1,225 | 13.5893 | 13.5424 | 13.5221 | −0.0203 [−0.0519, +0.0072] | −0.00089 |
| Gold, 2023–25 | 2,455 | 13.5950 | 13.5654 | 13.5489 | −0.0165 [−0.0357, +0.0012] | −0.00062 |
| Silver, 2025–26 | 1,225 | 13.9253 | 13.8905 | 13.8588 | −0.0317 [−0.0574, −0.0086] | −0.00112 |
| **Stress, 2023–26** | **3,680** | **13.7058** | **13.6745** | **13.6529** | **−0.0216 [−0.0371, −0.0071]** | **−0.00079** |
| All eight, 2018–26 | 9,509 | 13.3104 | 13.3091 | 13.2926 | −0.0165 [−0.0250, −0.0082] | −0.00058 |

- Stress win log loss went from 0.579215 to 0.578426, Brier from 0.19776 to 0.19745,
  and calibration slope from 1.051 to 1.023 (ideal 1). On DEV the slope worsened from
  0.988 to 0.954. Stress margin MAE went from 10.675 to 10.666; home bias edged up from +0.162 to +0.168.
- Against v10: −0.0530 [−0.0852, −0.0218] on Stress, but −0.0179 [−0.0380, +0.0013]
  over eight seasons. v10 was ahead in the five design seasons combined.
- Against #862 daily and #859 weekly on Stress: −0.0240 and −0.0374. All six #723
  hurdles passed. Differences against `ten`, `ten_return` and `matched`: −0.443, −0.240 and −0.242.
- **No demonstrated edge over the closing line.** The separate #671 diagnostic covered
  all 3,680 games: close 13.6686, difference −0.0158 [−0.0949, +0.0615]. The close
  can use later news. No odds or published ratings entered the challenger.

## Audit and limits

Code and protocol committed in `c6946dfc`, DEV sealed and pushed in `f59af710` before Stress.
Opus 5.6 High independently cleared that diff, reproduced DEV exactly and checked the
three adjustments by a separate as-of calculation on 200 games. The Stress replay
changed earlier forecasts by exactly zero; v10 matched its sealed Stress forecasts exactly.

The runner checks #863's forecast seals and reuses its private ratings rather than rerunning
its filter. The ratings files were first hash-pinned in **this** work, not in #863, so the
later player rows lack an independent contemporaneous seal. Earlier benchmark work saw
these seasons many times, and DEV was used to select features and coefficients. These
intervals do not account for that search or establish performance on new games. No
2026–27 data used. An operational version needs #863's daily inputs, plus season records
and a short history of player projections. Enrollment is a separate maintainer decision.

## Reproduce with the private artifacts

```bash
export PYTHONPATH=src VECLIB_MAXIMUM_THREADS=2
# Run at f59af710. D is the private artifact volume, O a new private output root.
C="$D/bil-frontier-out/shared/shared.pkl"
J="$D/bil-863-out"
python -m bil.evaluation.bil_joint_context_run dev --cache "$C" \
  --joint "$J/dev-r2" --output "$O/dev"
# Requires the committed DEV record. This is the locked historical run, not a new test.
python -m bil.evaluation.bil_joint_context_run stress --cache "$C" \
  --joint "$J/stress" --dev "$O/dev" --output "$O/stress" \
  --sealed "$D/bil-m12v2-out/756/stress/predictions.json"
python -m bil.evaluation.bil_xrapm_pure_run close --cache "$C" \
  --run "$O/stress" --lines data/processed/market-eval-671/v2-38e2fde/lines.parquet
```
