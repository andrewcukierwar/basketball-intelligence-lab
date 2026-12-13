# M12 data audit and corrected replays

The December review invalidated several of the original data and modeling
conclusions for #483–#488. The results below use pinned historical inputs.
The outcomes of these evaluation cohorts were already inspected, so the model
results are retrospective screens. The frozen model defaults stay in place.

## #483 Weekly mirror

The weekly LeagueDash selector now includes `player_bio`. The saved 2026–27
inventory contains the requested asset. Receipt tests exercise both a declared
size mismatch and a SHA-256 mismatch. The December 4 missing collector windows
are consistent with the logged reboot and resumption of GUI-session activity.
The maintainer-operated installation and its next successful receipt are open.

## #484 Split possessions and luck

The replay uses the frozen stable training keys and lineups. All arms use the
same training-only scoring level by stable/mixed disposition and
regular-season/playoff stage, and the same exposure on each evaluation
possession. The pooled and segment arms preserve ordinary free throws on
credited lineups. A segment gets positive mass from elapsed time, a one-second
base, and four seconds per ordinary free-throw attempt, normalized within
the possession. This is an exposure assumption for the replay. The model
includes 1,195,304 training and evaluation segments and preserves 8,503
eligible attempts on stopped-clock credited stints.

| Evaluation cohort | Possessions | Segment MSE change | Game-clustered 95% interval |
| --- | ---: | ---: | --- |
| All | 512,473 | −0.605 | [−1.145, −0.069] |
| Stable | 447,082 | −0.297 | [−0.906, +0.287] |
| Mixed | 65,391 | −2.705 | [−4.162, −1.255] |
| Playoffs | 32,692 | −0.407 | [−2.518, +1.796] |

The pooled arm's full-cohort change was −0.532 [−1.058, −0.017].
The new comparison resolves the earlier large intercept-driven swing.
Stable and postseason intervals still span zero.

The 2022–23 selection audit pools the regular season and playoffs. It identified
4 makes and 619 misses on threes outside the accepted, offense-owned pool
(4 makes and 577 misses in the regular season, and 42 playoff misses), plus
15 makes and 3 misses on ordinary free throws. The excluded threes account for about +628
expected-minus-actual points at the full-season box-derived shooter rates.
Their omission explains the direction of the negative in-pool luck
adjustment. The full-pool adjustment is still −0.254 points per 100 under
this final-box diagnostic, which includes later outcomes in the rate.

The follow-up holds the evaluation attempts fixed and changes the historical
estimation pool. Shooter rates use games observed strictly before the
scored game day, with earlier league rates for shooters without history.
Across 512,473 possessions, restricting rate estimation to admitted
attempts changes the full-pool swing from −0.161 to +0.096 points per 100,
a paired change of +0.257 [+0.254, +0.259]. The +0.096 estimate has a
game-clustered interval of [−0.145, +0.333]. It pools +0.443 in 2021–22
and −0.251 in 2022–23. Padding toward prior league rates changes the
pooled estimate to +0.598 [+0.359, +0.829]. Calibration varies with
season and shrinkage. Under the admitted raw rate, the pooled regular
season estimate is +0.002 and playoffs are +1.473.

The admitted raw rate still gives a stable-minus-full gap of −0.781
[−0.867, −0.697] points per 100. Expanding the possession denominator
removes the earlier 15.12% inflation on identical numerators. It changes
which attempts the model represents, and the stable sample still has
a different shooting mix.

Against the pooled arm on exactly the same possessions, the segment
arm changes MSE by −0.073 [−0.258, +0.103] overall, −0.094
[−0.294, +0.094] on stable lineups, and −0.153 [−0.750, +0.506]
in 171 playoff games. The intervals span zero in each slice. The
original advancement gate requires an upper interval bound at most zero.
The stable and playoff comparisons against the frozen baseline miss
that gate. The accounting ledger remains usable and the RAPM comparison
does not establish noninferiority.

## #485 Play-by-play and shot quality

Features v2.1 restores flagrant classification, separates offensive and
flagrant draws, excludes administrative foul actors, and marks period starts
with unknown pace. All 19 seasons rebuilt. In 2021–22 the output contains
204 flagrants, 203 with a credited draw, 73 linked clear-path fouls, and
1,526 technical fouls with zero credited draws. All 3,899,568 scored chart
attempts reconcile to chart shot value times make probability. Two chart 2P
misses carry the canonical `fg3` event label in 2022–23. The expected-points
field uses the chart value, and retains the canonical class separately.

One-year recency weighting reduced average make-probability
underprediction from 1.06 to 0.57 percentage points in 2021–22 and from 1.61
to 1.26 in 2022–23. Some underprediction remains. All available consecutive
pinned pairs train the chronological models, with 3,266 and 3,633 training
rows for the respective 2021–22 and 2022–23 folds. Ridge tuning uses earlier
splits. The following player-clustered intervals use 730 paired rows.

| Arm | Offense MSE change [95% CI] | Defense MSE change [95% CI] |
| --- | --- | --- |
| All | −0.04326 [−0.06900, −0.01658] | −0.01528 [−0.02527, −0.00484] |
| Expected-points shot quality | −0.02560 [−0.04974, −0.00149] | −0.000002 [−0.00702, +0.00701] |
| Make probability only | +0.00735 [−0.00075, +0.01568] | −0.00358 [−0.00706, −0.00029] |
| Turnovers | −0.01633 [−0.02940, −0.00325] | −0.00044 [−0.00130, +0.00044] |
| Possession context | +0.00561 [−0.00308, +0.01432] | −0.01089 [−0.02041, −0.00087] |

Both intervals for fouls, foul subtypes, and zone-only arms span zero. The
corrected full arm improves on both sides in these exposed folds.

## #486 Matchup defense

Train, K0, and court requests use the same strictly prior trailing 365-day
defender history. The box-centered correction tunes the exposure gate
(500, 1,500, or 2,500 partial possessions) and ridge penalty using player-grouped
splits inside the outer training sample, conditional on the frozen box
anchor. Defended FG conversion uses a 50-attempt prior-period league
rate. The luck-adjusted arm replaces defended 3P conversion with
expected makes per defended three using the shooter's previous box
attempts and a prior of 20 attempts at 35%. The rate is an opponent
shooting expectation. Raw starter position covers 63.23% of partial
possessions. The last unambiguous prior role within 365 days raises
coverage to 92.46% and leaves the unresolved remainder explicit.

| Arm | Regular court MSE Δ [95% CI] | Playoff court MSE Δ [95% CI] | Under-15 MPG K0 RMSE Δ [95% CI] |
| --- | --- | --- | --- |
| Playmaking | −0.000054 [−0.000080, −0.000028] | −0.000173 [−0.000293, −0.000059] | +0.02675 [+0.00366, +0.04912] |
| Shooting conversion | −0.000384 [−0.000439, −0.000329] | −0.000356 [−0.000577, −0.000142] | +0.03283 [+0.01007, +0.05608] |
| No raw conversion | −0.000044 [−0.000073, −0.000015] | −0.000116 [−0.000241, +0.000011] | +0.02678 [+0.00416, +0.04904] |

Playmaking clears the two court intervals and the +0.05 upper limit on
low-minute degradation in the original court-tuned replay. Its overall
opening-day RMSE still worsens by +0.01336 [+0.00377, +0.02218] across
1,829 player-seasons. The full arm also misses the low-minute limit
(upper interval +0.07907). Difficulty, roles/help, and shot volume
worsen on regular-season court MSE.

The opening-day follow-up leaves the court model in place and fits a
separate correction to opening-day box residuals. The first two seasons
use the box forecast because two earlier cohorts are required for
training and validation. Each candidate in 2021–22 and 2022–23 tunes
its gate and ridge penalty by expanding-season validation on completed
prior K0 targets. Each training label is rebuilt from that season's
possessions and the #28 penalty frozen at its close. This keeps the
final-origin evaluation penalty out of training and selection. Scoring
uses the frozen final-origin K0 target for comparability. Box-only is an
explicit selection candidate. Playmaking
selects 2,500 partial possessions and ridge 300 in both tuned folds.
Across the 934 player-seasons eligible for this tuning, its overall K0
RMSE change is −0.00095 [−0.00420, +0.00207] and its under-15 MPG
change is +0.00145 [−0.00278, +0.00544] over 155 player-seasons.
The new replay no longer shows significant overall K0 harm.

The opening-day (chronological-head) results were previously understated for
shooting conversion and the full arm. Shooting conversion is the only arm that
clears both court intervals, the overall chronological-head K0 interval, and
the +0.05 under-15 guardrail: overall K0 RMSE change is −0.00484
[−0.00779, −0.00199] across 1,829 player-seasons and the under-15 change is
+0.00120 [−0.00200, +0.00438] (upper bound well under +0.05). On the two
chronologically tuned seasons alone (934 player-seasons) it is −0.00943
[−0.01485, −0.00392] overall and +0.00256 [−0.00422, +0.00962] under 15. The
full arm's chronological-head K0 is also favourable — overall −0.01042
[−0.01708, −0.00401] and under-15 −0.00102 [−0.00720, +0.00508]; tuned seasons
−0.02034 [−0.03246, −0.00778] overall — but its playoff court interval crosses
zero, so it does not clear both court intervals. Do not conflate the two
heads: under the court-tuned head in the table above, shooting conversion
worsens overall K0 by +0.01568 [+0.00035, +0.02993] and its under-15 upper
bound (+0.05608) breaches the guardrail, while the full arm's under-15 upper
bound is +0.07907.

Disclosure: `matchup_potential_assists` is constant zero in all nine pinned
source files (`game_matchups_2018.parquet`–`game_matchups_2026.parquet`,
2,167,502 pair rows; verified 2026-12-13: sum and max are both zero in every
file, and the processed `potential_assists` sums to zero in every
2017–2025 season). The playmaking arm therefore includes
`potential_assist_rate` at zero contribution — where exposure is known the
rate is identically zero, so the arm is effectively estimated on
`assist_rate`, `fta_rate`, `foul_rate`, and `tov_rate`. This is disclosed, not
silently dropped: removing the feature would redefine the arm and require a
rerun, so the holdout preregistration freezes the arm as-is for comparability.

Leakage/placebo check (2026-12-13, retrospective and already exposed 2019–2022
folds; `scripts/matchup_v2_placebo.py`, seed 20261213). The control arm
reproduces the committed shooting-conversion court result exactly. Ablations
retrain and rescore the same folds: two-point only gives regular-season court
MSE −0.000359 [−0.000405, −0.000313] and playoffs −0.000246
[−0.000432, −0.000056], while three-point only gives −0.000017
[−0.000044, +0.000009] regular (interval crosses zero) and −0.000147
[−0.000282, −0.000016] playoffs, so the regular-season gain is concentrated in
2P conversion. Changing the league-shrinkage pseudo-count to 0, 10, or 200
attempts leaves the gain intact (−0.000336, −0.000347, and −0.000450 regular;
all intervals below zero), so the 50-attempt denominator is not driving it.
Placebos permute the tracking count frames within season and rerun training
and scoring: shuffling whole feature vectors across player-dates reverses the
regular-season gain to +0.000012 [+0.000006, +0.000018] with the playoff
interval crossing zero, and shuffling within each date (preserving every
date's league totals) gives +0.000026 [+0.000020, +0.000031] regular. A second
seed reproduces the regular-season reversals (+0.000010 and +0.000023).
Shuffling dates within each player-season leaves per-player season totals
intact and the gain persists (−0.000479 regular); that placebo moves
later-season counts into earlier windows, so it only rules out dependence on
exact day alignment — the player-destroying placebos and the strict as-of
tests (same-day and future games excluded, league mean ending the day before
the request, 365-day cap) are the leakage evidence. No code leakage was found:
the gain is tied to correctly assigned defender history, mainly 2P conversion.
The mechanism is not established — trailing-365-day pooled, shrunk conversion
can differ from the noisy split-half raw rates, and defended 2P% may proxy
persistent team, scheme, or schedule effects.

The residual 3P feature is observed defended makes minus the shooter's
expected makes, divided by the same defended attempts plus 50. It is
stored as missing for unsupported attempts. All 245,064 defender-game
rows with an observed 3P denominator reconcile it to the expected
denominator. Tested alone, residual 3P changes court MSE by
−0.000015 [−0.000043, +0.000011] in regular season and −0.000074
[−0.000205, +0.000058] in playoffs. Adding 2P and 3P attempt volume
also leaves both court intervals crossing zero. Both residual arms'
overall opening-day intervals cross zero on the two tuned seasons.
These feature outcomes were exposed and the tuning uses only one or
two earlier validation folds. Promotion remains open.

## #487 Lagged tracking and Combine

The tracking build now screens all 14 downloaded player families and
both hustle stages, including the added touch-location, efficiency,
miscellaneous, scoring, usage and bio families. Rates use positive
exposure and conversion rates use season-based 50-attempt shrinkage.
Within-source-season standardization preserves missing values. A separate
fit uses the later tracking era only. The full arm's pooled offense MSE
change is −0.02443 [−0.05275, +0.00306] and its defense change is
−0.00580 [−0.01220, +0.00090], over 1,249 player-seasons.

The Combine archive uses season-ending year. Exact-ID comparison with
the pinned draft archive shows 1,040 same-class overlaps and 50 earlier
Combine appearances after decoding that convention. No overlap is dated
after a player's verified draft class. The previous dating rule put
1,018 linked records on or after debut among 1,256 records with observed
debuts. The corrected rule yields zero in that check. There are 1,464
linked and 409 quarantined records. The actual December 22, 2020
opener admits 44 linked 2020 class records dated November 18, with 44
usable barefoot heights. The 2026 height artifact uses the pinned
October 20 opener schedule.

The draft-year rookie-only fit compares draft pick to draft pick plus
Combine on 107 player-seasons. Offense MSE change is +0.02804
[−0.01646, +0.06960] and defense is −0.01156 [−0.02568, +0.00192].
The intervals span zero.

## #488 Game context

Game-context v3 covers all 32,532 completed games through December 8,
2026. The [venue overrides](game-context-venue-overrides.csv) fill 253
games at documented historical home arenas and 19 exact game IDs. Source
citations are retained on the affected rows and the manifest hashes the
override table. The four 2003 Japan and 2011 London games are neutral.
The post-Katrina Phoenix and Sacramento games use the Baton Rouge and
Norman sites respectively. Austin's Moody Center has nine designated Spurs home
games, and Tampa's Amalie Arena has 35 designated Raptors home games
with corresponding away records. The schedule marks both as home
sites. The ledger fixes cross-DST offsets and preserves unknown trip
length after an unknown prior role.

All 65,064 team-game rows have coordinates and time zones. All 64,287
rows with a prior game in their season have travel distance, up from
63,390 in v2 and 49,260 in v1. The remaining 777 rows are first games.
All 344 Bubble team-games have travel distance. The campus coordinate
is shared by the Bubble courts.

The shortened 2011–12 and 2020–21 seasons use 66 and 72 games. Bubble
clubs use their known pre-restart count plus eight, with the eight
noninvitees excluded from the bound. The Bubble elimination check
compares worst-case final win percentages at the ninth-place bound.
Tie-dependent cases remain possible.

The schedule block improves RMSE by −0.0285 [−0.0476, −0.0076] over the
baseline in 4,957 games. Race terms beyond pregame win percentage improve
RMSE by −0.1827 [−0.2412, −0.1275]. In 1,130 March–April regular-season
games the RMSE change is −0.1682 [−0.2950, −0.0408], with a log-loss
interval crossing zero. Race features can capture nonlinear team strength.
The prior-anchored zero-home-advantage comparison over 177 neutral games has
an RMSE change of −0.0872 [−0.5179, +0.3422]. The pregame COVID-era
indicator and the separate postgame attendance strata cover all 1,171
games in that season. Witnessed coach assignments are tracked in #524.
Prospective capture is tracked in #483.

## Reproduction

Derived Parquets use the local paths below. The scripts write aggregate
JSON receipts to a chosen `--output` path. Run commands from the repo root
with its Python environment and the pinned inputs available.

| Issue | Derived input | Validation command and options |
| --- | --- | --- |
| #484 | `data/processed/stint-split-v1-reviewed` | `python scripts/stint_split_validate.py --split <derived> --output <json>` and separate runs with `--diagnostics` and `--causal-luck` |
| #485 | `data/processed/features-v2-1-audited` | `python scripts/features_v2_validate.py --features <derived> --split data/processed/stint-split-v1-reviewed --output <json>` and another run with `--coverage` |
| #486 | `data/processed/matchups-v2-remediation` | `python scripts/matchup_v2_validate.py --matchups <derived> --output <json>`; placebo/ablation study: `python scripts/matchup_v2_placebo.py --matchups <derived> --output <json>` |
| #487 | `data/processed/lagged-tracking-v2-1-release` | `python scripts/lagged_tracking_validate.py --tracking <derived> --output <json>` |
| #488 | `data/processed/game-context-v3-release` | `python scripts/game_context_validate.py --ledger <derived> --output <json>` |

Rebuild #485 with `python -m bil.features.pbp --cutoff 2026-07-01 --output <derived>`
and #486 with `python -m bil.features.defensive_tracking_v2 --cutoff 2026-07-01 --output <derived>`.
For #487 use `python -m bil.features.lagged_tracking --output <derived> --roster-root "$rosters" --official-ids "$rosters"/sportsdataverse-rosters/rosters_*.parquet`
with `rosters=data/raw/player-identity-2026-11-29`. For #488 use
`python -m bil.data.game_context --coordinates data/raw/m12-sdv/arena-coordinates.csv --additional-coordinates docs/research/game-context-venue-coordinates.csv --output <derived>`.
