# M15 · Alternatives to the APEX head (#1003, #1006, #1007)

**Experimental. Nothing is adopted.** Each plan was posted before its run: [schedule](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1003#issuecomment-8156064183), [refits and calibration](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1006#issuecomment-8156169073), [tactics, own arm and blends](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1007#issuecomment-8156169414). All cover 3,690 regular-season and 253 playoff games of 2021–22 to 2023–24, seasons that earlier studies have used. No market data.

The unchanged head scores 13.1843 on margin and 18.3255 on total in the regular season. The table gives each arm less that head, with 95% intervals from whole-week draws. Negative is better.

| Arm | Margin RMSE | Total RMSE | Seasons better on margin |
|---|---|---|---:|
| Travel direction | −0.0005 [−0.0042, +0.0031] | −0.006 [−0.014, +0.001] | 2 of 3 |
| Body clock | +0.0002 [−0.0002, +0.0005] | 0.000 | 1 of 3 |
| Schedule density | −0.0015 [−0.0061, +0.0030] | 0.000 [−0.007, +0.007] | 2 of 3 |
| All three | −0.0018 [−0.0078, +0.0038] | −0.006 [−0.016, +0.004] | 2 of 3 |
| Refit every month | +0.0008 [−0.0033, +0.0052] | −0.009 [−0.021, +0.003] | 1 of 3 |
| Nine tactical matchups | **+0.0147 [+0.0016, +0.0281]** | +0.010 [−0.016, +0.039] | 0 of 3 |
| Fixed 50/50 blend with JALEN v1 | −0.0276 [−0.0550, −0.0010] | – | 2 of 3 |
| Learned blend with JALEN v1 | −0.0223 [−0.0523, +0.0072] | – | 2 of 3 |
| Learned blend with own arm | +0.0012 [−0.0185, +0.0219] | – | 1 of 3 |
| Learned blend with JALEN v1 and own arm | −0.0269 [−0.0574, +0.0032] | – | 2 of 3 |

**No arm passes its rule.**

- **Schedule.** Direction adds nothing beyond rest, back-to-backs and miles. The body clock could hardly show anything: under the assumed one hour a day, a team is out of step in about 1% of games. Arrival times are assumed, not known.
- **Monthly refits** change the regular season by almost nothing. Log loss was level (−0.0001 [−0.0003, +0.0001]). Playoff totals improved by 0.117 [−0.200, −0.042]. The rule covers the regular season only, so this is a lead for its own registered test, not a result. Among the other arms, playoff totals got worse with tactics (+0.194 [+0.011, +0.387]) and with density (+0.021 [+0.004, +0.035]).
- **Win calibration.** A learned slope and home shift made log loss worse, by 0.0005 [+0.0002, +0.0009], and Brier by 0.0002. The home side's chance was 1.0 point too high on average, but the sign changed from season to season (+2.9, −1.5, +1.7), so past seasons do not correct it.
- **Tactical matchups** hurt margin forecasts. The head's own nine interactions added nothing either (#1016). Switch and drop coverage has no source.
- **The own arm**, team strength from final margins alone, scores 13.77. Its errors correlate 0.958 with the head's, and blends give it no positive weight to speak of: +0.02, −0.04 and −0.03 beside the head, −0.06 to −0.13 beside both.
- **Learned weights do not beat 50/50** (+0.005 [−0.005, +0.017]). For 2021–22 they were 0.60 and 0.36, fitted on JALEN's first three seasons. After that they land near half and half.

What still helps on average is JALEN v1, by about 0.03 points, though not in 2023–24 (+0.008). That is the arm already registered in the trial.

A possession simulator, a lineup-first model and a player-scoring model were not built. Each is a project of its own, and the results above give no sign that a further arm on the same data would add much.

```sh
R=artifacts/apex-upstream/2026-12-27/refresh-20261227T160806Z
.venv/bin/python scripts/m15_schedule_features.py "$PWD/$R" OUT.json
.venv/bin/python scripts/m15_model_alternatives.py "$PWD/$R" OUT.json
```
