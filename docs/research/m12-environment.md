# Schedule and standings beyond M11 (#561)

Keep a basic back-to-back adjustment as a comparator. No other block reliably
improved both eras after adjustment. These are exploratory historical results on
previously inspected seasons. No new model or live feature is adopted.

## Paired design

The [locked reference](m12-reference-v1.md) supplies every projected-minute
margin. For the 2,460 regular games of 2021–23 used in #349 calibration we
reconstruct the ten projected signals and require the fitted coefficients to
match the stored ones within 1e−9. These two seasons form one training panel
because both informed the frozen ensemble. Neither can provide an independent
validation fold for this comparison. The residual scale is 13.3521 points.
There is no stored ensemble probability, so every arm uses the same normal CDF
of its margin divided by that scale. Score home wins with natural log loss.

Fit residual points once before July 1, 2023 by ridge without a new intercept,
penalty 100 on each coefficient in the units below. This round constraint
shrinks noisy contrasts, especially home effects with about 82 observations
per team. No tuning or prospective registration. Keep the underlying M11
home intercept and projected minutes fixed even on designated neutral games.
The basic correction uses home minus away back-to-back flags (−2.274 points
when only the home team played yesterday). The adjusted control adds indicators
for home team and arena ID, both off at neutral sites. Unseen categories get
no increment. Fit each block separately alongside the control terms, repeating
with and without those indicators. All arms cover the identical 3,680 regular
games in #536. Cross-check both team IDs, orientation, date and outcome.
Ten other #488 games are neutral sites outside #536, five each in 2024–25 and
2025–26. Keep their IDs in the exclusion list.

Use the [corrected #488 ledger](m12-data-remediation.md) and its pinned NBA–ESPN
crosswalk and schedule times. Verify the manifest, ledger and individual file
hashes before use. Apply #537's field guard and retrospective daily date rule.
Treat the schedule as a historical proxy at Eastern midnight. Changes after
that origin cannot be reconstructed. Standings and previous games must predate
the fixture. No attendance, coaches, actual minutes or actual tip enter the fit.

- Rest includes days off beyond one capped at three, three in four, four in
  six, and consecutive road games beyond the first. Use home minus away.
- Travel includes prior-arena distance in thousands of miles and eastward
  and westward hours. Compute offsets at the same instant with IANA zones
  for the two arenas, including temporary venues. This removes clock changes
  in place. Include a home early-start term in hours before 17:00 local
  and the difference in early hours at each prior arena relative to local.
  Neither distance nor the prior clock proves a team's itinerary.
  No previous venue means no route contribution and an unknown-route flag.
  Missing times give no start term and use noon UTC for offsets. The matched
  diagnostic needs both routes, a venue ID and a same-date valid schedule
  time. Each season has 30 opening team-games without a route and Silver
  also has 14 team-games without an ESPN time and venue ID. Eight more
  team-games have an ESPN time on the original date of a rescheduled game.
  We discard those times and use the makeup date for rest and travel.
- The [source audit](game-context-ledger.md) supports Denver at 5,280 feet
  and Salt Lake City at 4,327 feet at city level only. Other elevations
  remain unknown. Compare the combined city indicator with an additional
  home minus away indicator for playing in either city last game with at most
  two intervening days off, conditional on playing there again. Training
  has 164 such city games and 88 unequal recent exposures. This is a proxy
  for recent exposure. City effects overlap team and arena indicators, so
  ridge allocation among them is weakly identified.
- Record is pregame win fraction centered at .500 with no shift on debut.
  Race tests proximity within two games of the conference cutoff and the
  conservative wins-bound elimination flag, each active only in March–April.
  Missing evidence gives no increment. These flags convey no intent.

## Evidence

Each cell gives change in margin RMSE in points and change in log loss.
Negative favors the row. Intervals below cover RMSE, paired Monday–Sunday
Eastern weeks, 10,000 draws with seed 535. The JSON also contains week
intervals for log loss and game-resampling sensitivity for both metrics.

| Added terms and comparator | Gold, 2,455 games | Silver, 1,225 games |
|---|---|---|
| Basic vs frozen | −.0748 [−.1208,−.0287] / −.00363 | −.0227 [−.0886,.0421] / +.00019 |
| Home and venue vs basic | +.0355 [−.0107,.0822] / +.00160 | +.0863 [.0187,.1499] / +.00406 |
| Rest vs adjusted | +.0001 [−.0099,.0102] / +.00012 | −.0089 [−.0215,.0040] / −.00042 |
| Travel vs adjusted | +.0183 [−.0101,.0462] / +.00113 | −.0036 [−.0347,.0271] / +.00013 |
| Both vs adjusted | +.0174 [−.0125,.0469] / +.00122 | −.0117 [−.0447,.0193] / −.00024 |
| City vs adjusted | −.0003 [−.0023,.0016] / −.00001 | −.0002 [−.0034,.0030] / −.00003 |
| Recent exposure vs adjusted city | +.0001 [−.0039,.0043] / −.00002 | +.0096 [.0021,.0168] / +.00019 |
| Record vs adjusted | +.0142 [.0037,.0254] / +.00078 | +.0225 [.0014,.0426] / +.00150 |
| Race vs adjusted | −.0021 [−.0108,.0063] / −.00014 | −.0069 [−.0161,−.0003] / −.00033 |

The frozen RMSEs were 13.9345 and 14.4140. Basic scored 13.8597 and
14.3913. The adjusted control did worse in both periods. Use it to check
sensitivity to venue and team, and keep basic as the simpler benchmark.
Race vs basic in Silver gave −.0082 [−.0173,−.0011] on margin.
City alone vs basic gave −.0034 and −.0026, shrinking toward
zero after adjustment. The small Silver race improvement crosses zero
under game resampling [−.0168,.0028]. Multiple comparisons and weak
identification preclude causal claims about altitude, fatigue or motivation.

| Slice | n | Rest + travel vs adjusted | Record vs adjusted | Race vs adjusted |
|---|---:|---|---|---|
| Gold 2023–24 | 1,230 | +.0136 / +.00136 | +.0207 / +.00109 | −.0025 / −.00031 |
| Gold 2024–25 | 1,225 | +.0212 / +.00107 | +.0077 / +.00047 | −.0017 / +.00002 |
| Gold March–April | 688 | +.0228 / +.00001 | +.0208 / +.00075 | −.0067 / −.00041 |
| Silver March–April | 335 | +.0150 / +.00078 | +.0489 / +.00314 | −.0236 / −.00110 |
| Gold excluding neutral | 2,451 | +.0167 / +.00118 | +.0143 / +.00078 | −.0021 / −.00014 |
| Gold supported | 2,424 | +.0175 / +.00122 | +.0140 / +.00079 | −.0022 / −.00015 |
| Silver supported | 1,198 | −.0143 / −.00032 | +.0213 / +.00148 | −.0071 / −.00034 |

Silver has no neutral games in the reference. Four neutral Gold games give
+.2604 / +.02629 for the combined schedule block. This is too little to
generalize. The late slices cover only 14 and 7 weeks.

## Reproduce

Use the private fixture from #536 and a fresh output path.

```sh
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.evaluation.m12_environment \
  --data "$ROOT/data" --fixture "$FIXTURE" --output "$OUT"
```
