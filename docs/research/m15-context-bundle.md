# M15 · The Tier 1 bundle: refits, schedule, incentives and referees (#1006)

**Ready to propose. Nothing is adopted.** Evidence: **Experimental**, on exposed seasons. The [plan and its rule](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1006#issuecomment-8165537142) were posted before the first fit. Under ADR-0145 sensible upgrades are judged together: they must do no harm and keep stable weights. No market data and no EPM.

The reference is the unchanged APEX H2 head on a full rebuild of ratings, minutes and enrichment (December 28 builder). Each new weight starts from zero with one fixed prior width of 0.3. Nothing was tuned.

## Result

RMSE and log loss less the reference, regular season, with 95% intervals from whole-week draws. Negative is better.

| Bundle | Games | Margin RMSE | Total RMSE | Log loss |
|---|---:|---|---|---|
| Limit for the upper end | | +0.02 | +0.05 | +0.001 |
| All five channels, 2021–24 | 3,690 | +0.0007 [−0.0074, +0.0086] | −0.033 [−0.056, −0.010] | +0.0002 [−0.0002, +0.0005] |
| **Without coaches, 2021–24** | 3,690 | +0.0006 [−0.0076, +0.0085] | −0.033 [−0.057, −0.009] | +0.0002 [−0.0002, +0.0005] |
| Final bundle, 2024–26, read once | 2,460 | −0.0144 [−0.0232, −0.0051] | −0.010 [−0.048, +0.028] | −0.0001 [−0.0007, +0.0006] |

- **Coaches came out by the rule.** The weight of an interim coach on the margin changed sign (+0.03, −0.05, −0.06 points). All other weights kept theirs.
- **The final bundle** is monthly refits, schedule, late-season incentives and referees. It passes on 2021–24, the seasons that decide.
- **2024–26 is a description, not a second test.** Margin was better in both seasons (−0.014 and −0.015). The gain on totals was smaller there and could be chance.
- **Playoffs decide nothing.** Totals improved by 0.156 [−0.270, −0.056] in 2021–24 (253 games) and not in 2024–26 (+0.030 [−0.084, +0.158], 169 games).
- **No leakage found.** Changing every result after January 16, 2023, or after February 10, 2024, left all earlier forecasts of the final bundle exactly the same.

## What each part does

Alone, over the same 3,690 games:

| Channel | Margin RMSE | Total RMSE |
|---|---|---|
| Monthly refits | +0.0008 [−0.0033, +0.0052] | −0.009 [−0.021, +0.003] |
| Schedule | −0.0019 [−0.0079, +0.0036] | −0.006 [−0.017, +0.004] |
| Coaches | +0.0001 [−0.0003, +0.0004] | +0.001 [−0.001, +0.003] |
| Incentives | −0.0005 [−0.0016, +0.0006] | −0.001 [−0.003, +0.002] |
| Referees | +0.0003 [−0.0030, +0.0039] | **−0.017 [−0.030, −0.004]** |

Points that a typical case moves, in the three seasonal fits:

| Input | Margin | Total |
|---|---|---|
| Moved east | −0.10 to −0.17 | +0.21 to +0.33 |
| Moved west | +0.14 to +0.20 | −0.33 to −0.43 |
| Third game in four nights | −0.19 to −0.21 | −0.10 to −0.21 |
| Fourth game in six nights | −0.10 to −0.15 | −0.31 to −0.37 |
| Out of the race | +0.06 to +0.10 | −0.14 to −0.15 |
| Out, with an own pick to lose for | +0.05 to +0.09 | −0.16 to −0.18 |
| Referee crew | +0.07 to +0.12 | +0.11 to +0.43 |

- **Referees** are the only channel with a gain of its own, on totals.
- **Incentives** have the wrong sign for tanking: teams with a pick to lose for did slightly *better* than forecast. The head may already hold their weak lineups. Read this as a small correction, not as evidence about motive.

## Limits

- **Referees are Inferred for live use.** The crews come from box summaries recorded after the game. The league names crews at about 9 a.m. on game day, and a late change would not show here. Live use needs a morning source of assignments, which does not exist yet. Until then the crew's value would be zero.
- Crews of 2024–26 come partly from a newer form of the same summaries. Both forms name the same crew in all 1,384 games that have both. Three games of 2025–26 have none.
- All seasons were used by earlier studies. The gains are small beside a margin error of about 13 points.
- The benched-regular ratio (#1005) works at T−0 only and is not part of this fit.
- The registered trial of 2027 stays on the unchanged head. This bundle would need its own version.

```sh
.venv/bin/python scripts/m15_context_bundle.py REBUILT_BUNDLE CREWS.parquet \
  data/processed/pick-protections-939-v3/spring.parquet OUT.json        # 2021-24, decides
.venv/bin/python scripts/m15_context_bundle.py REBUILT_BUNDLE CREWS.parquet \
  data/processed/pick-protections-939-v3/spring.parquet OUT.json 2026   # the one later look
```

`REBUILT_BUNDLE` needs its replay beside it. `CREWS` has `game_id` and `official_id`, read from [the public copy of the league's box summaries](https://github.com/sportsdataverse/hoopR-nba-stats-raw).
