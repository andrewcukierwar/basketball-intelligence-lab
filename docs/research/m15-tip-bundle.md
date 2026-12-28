# M15 · The ratio rule at tip, alone and beside the Tier 1 bundle (#1005, #1006)

**The ratio alone is ready to propose. Together with the bundle it misses one limit by a hair. Nothing is adopted.** Evidence: **Experimental**, on exposed seasons. Starters and inactives come from records made after the games, so any live gain is **Inferred**. The [plan and its rule](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1005#issuecomment-8166364201) were posted before the run.

The live rule cuts a regular who is off the five, but not inactive, to about 0.4 of his projected minutes. The [ratio rule](m15-lineup-scenarios.md) learns actual over projected minutes from earlier days (0.70 at the end). Both are scored here on the December 28 rebuild of ratings, minutes and enrichment, with the unchanged APEX H2 head and with the final head of the [Tier 1 bundle](m15-context-bundle.md). Nothing was tuned.

## Result

3,690 regular-season games of 2021–24. Each arm less what runs today: the unchanged head with the live rule. 95% intervals from whole-week draws, negative is better.

| Arm at tip | Margin RMSE | Total RMSE | Log loss | Minutes error |
|---|---|---|---|---|
| Limit for the upper end | +0.02 | +0.05 | +0.001 | better each season |
| Ratio | +0.003 [−0.007, +0.012] | −0.007 [−0.017, +0.003] | +0.0003 [−0.0002, +0.0008] | −0.87 [−0.99, −0.76] |
| Bundle | +0.001 [−0.008, +0.009] | −0.035 [−0.058, −0.010] | +0.0002 [−0.0003, +0.0006] | 0 |
| Ratio and bundle | +0.003 [−0.010, +0.016] | −0.041 [−0.068, −0.014] | +0.0004 [−0.0003, **+0.0011**] | −0.87 [−0.99, −0.76] |

- **The ratio alone passes** all three limits, and its minutes are better in every season (−0.91, −0.89, −0.81 a team).
- **Ratio and bundle do not pass.** The upper end for log loss is +0.00106, over the limit of +0.001. The rule was fixed before the run and stays.
- **The ratio does not improve game forecasts.** Margin and log loss lean slightly the wrong way, most in 2023–24 (+0.012 and +0.0008). What it buys is better minutes for each player, which a reader of the forecasts sees.
- **Playoffs, no decision:** the ratio was better than the live rule on log loss (−0.0013 [−0.0021, −0.0004]) and minutes (−1.32 [−1.70, −0.96]) in 253 games.
- **Reported without a decision.** In the 2,300 games with a benched regular, the ratio less the live rule was +0.005 [−0.011, +0.019] on margin and −1.40 [−1.54, −1.25] on minutes. The live rule less T−30 was −0.013 [−0.031, +0.006] on margin and −0.0008 [−0.0019, +0.0003] on log loss, so the known fives lean towards helping, without being clear. In the playoffs log loss was worse with them (+0.0022 [+0.0001, +0.0040]).

This agrees with the [earlier study](m15-lineup-scenarios.md), which used the old archive: the ratio gives better minutes than either T−30 or the live rule, and the choice between the two rules hardly moves the margin.

The registered trial of 2027 keeps the live rule. Reproduce in about a minute, with the inputs of the [bundle study](m15-context-bundle.md):

```sh
.venv/bin/python scripts/m15_tip_bundle.py REBUILT_BUNDLE CREWS.parquet \
  data/processed/pick-protections-939-v3/spring.parquet OUT.json
```
