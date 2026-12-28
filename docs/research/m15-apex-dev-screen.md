# M15 · Historical APEX development screen (#1006 and #1007)

These results use archived forecasts generated before the #1000 Four Factor week boundary fix.

Plan written before computing the comparisons. Prior APEX studies exposed these seasons. This is exploratory. No promotion or future-season claims.

Use the archived regular-season replay. Train corrections on season ends 2019 onward strictly before each target season (2022, 2023 and 2024). Fit no market data. Compare pooled and annual margin RMSE against H2. Check game-level ledger closure before removing one contribution group at a time with coefficients fixed. These are sensitivities, not refitted feature ablations. Include JALEN v1 and the 50/50 blend as controls.

Test a small LightGBM residual on H2 margin, H2 total and grouped margin contributions, using 30 trees, learning rate 0.03, four leaves, 150 minimum observations per leaf and L2 penalty 10. Compare prior-season residual means with in-season daily, Monday and monthly adjustments shrunk toward zero by 200 game equivalents. Use only completed dates before the start of each period. Include totals corrections on combined totals. Show 95% paired Monday-week bootstrap intervals (2,000 draws, seed 1006). No selection on held-out seasons or adjustment of frozen forecasts.

## Findings

Across 3,690 regular-season games in 2021–22 through 2023–24 the archived H2 margin RMSE was 13.1843. The archived JALEN control scored 13.1749 and the 50/50 blend 13.1567 (blend minus H2 −0.0276, 95% interval −0.0548 to +0.0008). JALEN lineage was not independently reverified. The nonlinear residual scored 13.1859. Daily, weekly and monthly corrections scored 13.1838, 13.1826 and 13.1799. None separated clearly from H2.

Removing Four Factors gave 15.2251. Removing team/form, rest/travel, pressure and talent contributions gave 13.2282, 13.2203, 13.2109 and 13.2053 respectively. Removing matchup or clutch changed RMSE by less than 0.002. Combined total RMSE was 18.1719 versus H2 alone at 18.3255. Daily, weekly and monthly total corrections scored 18.1806, 18.1850 and 18.2006. Multiple exploratory tests without multiplicity adjustment. Keep current defaults.

## Rotations and omitted players

On 7,885 comparable team-games over the same seasons including playoffs, APEX misallocated 30.38 minutes per team, plain proportional probability × conditional minutes 30.81, and the mean of 64 joint #567 draws 31.53. Paired game bootstrap intervals for excess error were +0.404 to +0.444 and +1.089 to +1.212 (2,000 draws). One Toronto team-game (0022100494) was infeasible with play probabilities summing to 4.04. Both deterministic errors there were 115.65. Sampling noise may penalize the simulated mean. No late lineup confirmation, usage redistribution or margin effects were evaluated.

Used the standard deviation of played-player residuals for season ends 2019–21 (5.929 minutes). Derived start-given-play by capping the ratio at one. Sampled regulation only. Nominal 80% intervals covered 89.3% of roster candidates on average across team-games and 79.1% of candidates who played, excluding omissions. The latter is outcome-selected.

APEX's pregame pool missed 344 appearances in 285 team-games including 18 starts. Count omitted minutes as a zero forecast in half-L1. Total omitted mass 3,879.10 minutes agreed with appearance boxes to within two seconds per team-game. Within 30 days through game day, 169 omissions had a signing, 51 a trade and five a waiver award. No such event was captured before its game. Do not feed these retrospective joins into a pregame model. Prioritize timestamped roster capture.
