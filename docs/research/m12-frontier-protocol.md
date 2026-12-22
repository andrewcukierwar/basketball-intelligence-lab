# M12 offline research protocol: data tiers, budgets and scorecards

- **Issues:** #766 (BIL Pure), #768 (Frontier 2.0); used by #767, #769–#782.
- **Window:** offline development through **2026-12-31 23:59:59 America/New_York**.
- **Evidence tier:** `retrospective_exposed`, `prospective_claim: false`. Seasons 2021-22 to
  2025-26 were inspected repeatedly (v1–v10). Nothing here is a confirmatory holdout.
- **Fixed before** any new Frontier 2.0 or BIL Pure candidate is scored. Earlier results are
  not regraded and no registration changes.

## 1. Immutable reference

`v3-xRAPM-v10` (#756 / PR #757, merge `e1dcd00`, scored commit `3236c12`) is pinned as a
research reference, not the adopted incumbent.

| Artifact | SHA-256 |
| --- | --- |
| development lock | `08442c2f0c61b6e07efb43f69a802abd5c85971cf0e8cab5860ef4a783325147` |
| stress decision | `39b24912bfc8ac45ea937f78c9f0b01644eb964e428bf0e2ea79843cdbf52014` |
| predictions (3,680 rows) | `d11127f8265ccff52677cda74734213231325c039684c5fbf2c2dd37432627cb` |

## 2. Forecast clock and universe

Home margin including overtime, NBA regular season, information available at **T−30**.

- Development: 2021-22 and 2022-23 (2,460 games). All selection happens here.
- Stress: Gold 2023-25 (2,455) and Silver 2025-26 (1,225); 3,680 games.
- Every model is scored on all keys. A missing forecast uses a declared earlier-only
  fallback and is counted; it is never dropped.
- Walk-forward only: weekly (Monday) refit on games matured before the first day of the week.

## 3. Data tiers

No tier contains a market field. All sources are private, noncommercial research inputs
([data-sources.md](../data-sources.md)); nothing under `data/` is committed.

| Tier | Contents | Span used | Main limits |
| --- | --- | --- | --- |
| **B — baseline** | Box logs, appearances, play-by-play possessions and stints, schedule/context, static player bio, the frozen ten arm exports | box 1996-97 on; possessions 2014-15 on; arm exports 2021-22 on | final revised statistics |
| **H — extended history** | B plus longer box/possession history, playoffs, draft history, `sdv_current_impact` | box 1996-97 on; possessions 2014-15 on; `sdv_current_impact` 2012-13 on | 2016-17 possession gap in some audited channels; older eras lack tracking |
| **F — full eligible** | H plus official injury reports (#669 ledger and SDV), roster events (ADR-0040), matchups (#486), per-game tracking (#672), dribble and closest-defender splits (#673, ADR-0089), Synergy (#673), G League, NCAA and transactions (#674, ADR-0085) | injuries 2018-19 on; tracking and matchups about 2017-18 on; G League 2019-20 on | season-level splits are usable only lagged by one season; missing coverage is not random for rookies and low-minute players |

A family that cannot use a source records it as unsupported. Missing values use an explicit
cold start; they are not imputed from later seasons.

## 4. Timing approximations (audit, #766)

`bil.evaluation.m12_pure_audit` on the pinned inputs; counts are in
[m12-v10-audit.json](m12-v10-audit.json). **Inferred** from retrospective captures.

| Input | Clock used | Approximation |
| --- | --- | --- |
| Official injury report (#669) | latest report whose printed publication time is ≤ first printed tip − 30 min | 824–1,081 games a season use a report stamped **exactly** at the origin. Real delivery, parsing and sealing take time, so live results may be worse. #782 measures this; #783 must require witnessed delivery. |
| SDV injury backfill | `report_datetime` ≤ min(ESPN tip − 30, ledger origin) | ESPN tip is the final start time; the retrospective capture cannot prove what was published |
| Roster events | effective date strictly before game day (ADR-0040) | retrospective capture; transaction time of day unknown |
| Arm and #684 ratings | latest origin ≤ game day, built from earlier games | rebuilt later from revised source data |
| `sdv_current_impact` | weekly snapshot `as_of` ≤ game day, `last_game_date < as_of` (0–6 days old) | release was built in 2026; its go/no-go gate saw 2014–2026 aggregates |
| Player height and weight | season captures through the current season | retrospective static values |
| Box scores, possessions, tracking | strictly earlier games | final corrected values, not the first publication |
| Closing lines | never a model input | evaluation only, after a decision is sealed |

## 5. Candidate budgets and selection

- **Each Frontier 2.0 family:** (a) the unchanged replica, (b) a data-only refresh where the
  family's inputs allow one, and (c) at most **four** prespecified methodological variants.
  Select by pooled development RMSE; break ties by log loss. Run stress once, for the
  replica, the refresh and the selected variant.
- **Ensemble (#779):** one configuration each of equal, family-balanced, regularized
  weighted, Bayesian stacking and context-conditioned blends.
- **BIL Pure (#780–#782):** at most eight prespecified changes to v10 in total. The first limit was
  six; the maintainer approved two more on 2026-12-21, for rerunning #781 on the rebuilt Frontier
  2.0 families, with all eight reported. They are: #781's enhanced Core6 and blend on the first
  families, #782's four corrections, and #781's enhanced Core6 and blend on the v2 families. The
  rerun uses the same head, blend and development rule as the first.
- **Penalty and shrinkage grids inside a variant** count as part of that variant only when
  chosen by walk-forward fit on earlier games. Any grid chosen by development RMSE counts
  each point against the budget.
- **Multiple search:** every report states the number of variants tried, including failures.
  Intervals are nominal and are not corrected for the search; say so next to each result.
- **Advance rule for a variant (development only):** lower pooled development RMSE than its
  own replica and pooled development log loss no worse by more than 0.001. Otherwise
  **retain** the replica. Stress is scored once after that decision and is report-only: it
  cannot change the selected variant or the decision. Every variant exports predictions.

## 6. Common game contract

All game comparisons share the same games, T−30 rosters, `Return-EB-v6` minutes,
availability panel, rest, travel, altitude, home court, fallbacks, weekly refit clock and
probability calibration. Only the rating signal changes between arms. BIL-specific rating
features are excluded from Frontier 2.0 heads.

## 7. Game scorecard

RMSE, MAE, bias (predicted − actual), win log loss, Brier and calibration slope, for each
development season, 2023-24, 2024-25, 2025-26, Gold, Silver and combined. Paired
differences use a bootstrap clustered by week (10,000 draws, seed 535).

## 8. Player scorecard

Scored separately from games. Talent is **not** inferred from game RMSE alone.

- **Target:** later possessions, with the ratings available before each game and the actual
  five-man units. This conditions on who played, so it is a rating diagnostic and not a
  pregame forecast.
- **Scores:** possession RMSE after one earlier-only scale and level fit, and offence and
  defence separately where the arm publishes both.
- **Subgroups** (players among the ten on the floor): a unit not seen on an earlier day of
  the season (lineup transfer); at least 2 rookies; at least 5 who changed team since the
  previous season (trades); at least 3 whose minutes per game moved by 8 or more (role
  change); at least 4 under age 23; at least 2 aged 33 or older (aging).
- **Fit:** level, offence and defence signal coefficients and context coefficients are fit
  on earlier seasons only; 2021-22 is the warm-up, so 2022-23 to 2025-26 are scored.
- **Stability:** correlation of a player's rating between consecutive season ends, among
  players with at least 500 minutes in both.
- **Uncertainty:** week-clustered paired bootstrap, as above.

## 9. Reporting

Each study records code commit, input hashes, variant list, all scores, fallbacks, failures,
runtime and a retain/advance decision. Independent review precedes acceptance. A justified
negative result counts. No market input, automatic enrollment, promotion or live install.

## 10. Plus variant addendum (fixed before the first Plus score, 2026-12-21)

Every Plus keeps its replica's as-of offence and defence rating as the prior mean
(`bil.models.m12_plus`). The complete search is `VARIANTS` in
`bil.evaluation.m12_plus_eval`: four variants per family, forty in total. Fixed constants,
none tuned on a score:

| Mechanism | Definition |
| --- | --- |
| Update | ridge on earlier current-season possessions, centred on the prior; penalty 16,000 per player side (8,000 responsive; 12,000/24,000 asymmetric) unless a variant says otherwise; refit at the first game day of each week |
| Recency | adds the previous season, weights halving every 90, 180 or 365 days |
| Luck target | the strict as-of `y_w50` possession adjustment (#314/#355) |
| Team hierarchy | team offence and defence effects, penalty 2,000 |
| Adaptive / reset | movers and players whose minutes moved 8+ per game: penalty multiplied, or prior shrunk toward −1 per side |
| Replacement | prior weight `m/(m+250)` in career minutes, remainder at −1 per side |
| Aging | ±0.5 points per 100 for under-23 and 33-plus |
| Feature priors | ridge (penalty 50) of earlier seasons' season-end rating updates on per-36 box, role, age and size features, plus interactions or tracking; zero until one earlier season exists, so they act from 2022-23 |
| Calibrated | replica multiplied by its earlier-season possession slope; 1 in 2021-22 |

Data-only refresh is not available: each frozen export already uses data up to every
origin. ARC input ablations need ARC's own refit pipeline and are not supported.

**Amendment, same day, after one family.** The first run used a 4,000 penalty (2,000
responsive, 3,000/6,000 asymmetric) on EPM only. All four variants scored worse than the
replica on development (13.131-13.148 against 13.073), and a possession check of the plain
update over 2022-23 to 2025-26, which includes stress seasons, was also worse (+0.008 RMSE).
The penalty was then set from `residual variance / prior variance` as above, not from a
grid. This breaks the equal budget for EPM (eight variants) and lets stress information
shape the update mechanism, so stress is not a clean report-only check of it. The original
forty-variant search was then run for every family and is reported beside the amended one
(80 trials in total).

## 11. Estimator-native Plus v2 addendum (#810–#819, 2026-12-21)

The maintainer did not accept the shared wrapper of section 10 as the family upgrades. It
stays as the "v1 wrapper" comparison. Each family is now refit inside its own estimator, one
at a time. A family's grid is committed here **before** that family is scored.

An earlier draft of this section put xRAPM v10's blowout weights, luck target and one common
prior model into a layer every family shared. It was withdrawn before any family was scored.

**Stress exposure.** The v1 and v10 stress results were already known when this was written.
No stress number here is a clean holdout.

**What families share:** hash-pinned inputs (`plus2.data`), linear algebra (`plus2.solver`)
and the two scorecards. **What each family owns:** its seasons, response, row weights,
context, training labels, prior, dynamics, penalties and grid.

- **Possessions:** `panel-cache-v2`, the panel xRAPM v10 reads. A family may use it from
  2002-03 where its method calls for long history, and from 2014-15 otherwise. 2002-03 is
  history only, never a label season (ADR-0045). Bronze 1996-2001 play-by-play is not used
  (ADR-0068); box scores from 1996-97 may be.
- **Known gaps:** there is no per-game hustle source, so hustle is season totals lagged one
  season. Matchup `switches` and `help_*` are zero throughout and are not read. Matchup
  `*_pp` columns are exposures, not rates.
- **Clocks:** a rating served on a day uses games before that day. Season totals become
  readable on 1 August after the season, or 1 November 2020 for 2019-20.
- **Settings** are chosen on seasons before 2021-22 and count as part of their variant.
- **Arms:** the sealed replica; the v1 wrapper's selection; `native_replica`, a rebuild of
  the replica's structure that checks the engine and cannot be selected; `data_refresh`, the
  replica structure with richer inputs; and at most four method variants.
- **Selection:** the development-only rule of section 5, among the replica, `data_refresh`
  and the variants. Stress is scored once, for the reported arms.
- **Clone check:** each family reports the correlation of its game signal with xRAPM v10's
  signal and with its own replica's, for every arm. A variant that tracks xRAPM more closely
  than the replica does is flagged in its report.

### 11.1 EPM+ v2 (#810)

EPM's documented pipeline on actual points: Estimated Skills, a box SPM on long-window
RAPM, a tracking SPM, then a daily RAPM centred on that prior. #240 found that projected
rotations worsen Estimated Skills, and #283 concerns the forecast head, so neither enters.

- **Skills:** decay {45, 90, 180, 365, 730, 1,460 days} and four padding levels per
  statistic, by next-game error, 2010-11 to 2016-17.
- **Box SPM:** ridge on makes, misses, counting rates and minutes. Labels are prior-free RAPM
  from 2003-04 to the season before (penalty 1,000).
- **Tier F block:** what the box SPM misses since 2017-18, regressed on tracking, matchups and
  lagged Synergy, shot splits and hustle (penalty 30). EPM documents this for defence; the
  offensive half is an extension. It also adds a rookie prior from draft slot, age and
  college rates, weighted equally with the box prior at 500 possessions.

| Arm | Prior | Half-life and O/D penalties |
| --- | --- | --- |
| `native_replica` | box SPM on this and last season's raw rates | 365 days, 4,000/4,000 |
| `data_refresh` | the same plus the Tier F block | same |
| `skills` | box SPM on Estimated Skills | same |
| `skills_tierf` | the same plus the Tier F block | same |
| `skills_od` | as `skills` | {180, 365, 730} days × {1, 2, 4, 8, 16 thousand}² by possession error over the next seven days, 2018-19 to 2020-21 |
| `skills_tierf_od` | as `skills_tierf` | same grid, tuned separately |

**Correction after the first run (2026-12-21).** Independent review found two faults in the code
scored at `731480ec`. Season totals for 2019-20 were readable from 1 August 2020, before that
season ended, which reached the tuning of `skills_tierf_od`. The tuning blocks were seven game
dates long rather than seven days. Both are fixed and the family is rerun on the unchanged grid.
Its first development and stress results had been seen by then; no setting was changed in
response to them.

### 11.2 xPM+ v2 (#811)

xPM's own form: a non-negative stack of four estimates per side, fitted to earlier seasons'
game margins with expected minutes. `P` is a season-ahead box and demographic prior, `R` a
decayed game-state RAPM with no prior, `B` the last 90 days of box rates and `M` 60-day
plus-minus. No component is a prior-centred RAPM.

- **Stack:** regular-season games from 2006-07 to the season before, weekly origins before
  2021-22 and daily after.
- **Luck:** free throws and threes at the shooter's expected make, plus a share of twos. The
  two-point gap is a replay of the panel's own chain (`plus2.luck`); each season is accepted only
  if its free-throw and three-point part equals the panel's.
- **Box penalties:** by error on target seasons 2008-09 to 2017-18, each from earlier ones.
- **Known differences from the replica:** rates are per 100 possessions and relative to the
  league; a start is a top-five minutes game in every season; the fouling control uses the
  last two minutes with a 1 to 12 point lead.

| Arm | Box inputs | Possession fits |
| --- | --- | --- |
| `native_replica` | last season's 20 rates, demographics | replica rows only; 730 days, 2,000/1,000, a quarter of twos |
| `data_refresh` | same | every panel row, same settings |
| `history` | adds a three-season window; lagged tracking, matchup, Synergy, shot-split and hustle inputs on what the prior missed | as `data_refresh` |
| `nonlinear` | `history` plus squares and products of rates, age, height and experience | as `data_refresh` |
| `targets` | `history` | tuned: {365, 730, 1,460} days, {0.5, 1, 2, 4, 8 thousand}², and for each side actual points or 0, 25, 50 or 100% of two-point luck removed |
| `full_phase` | `nonlinear` | as `targets`; `P` and `R` weights also move over a season's first 60 days |

Tuning is by error on actual points over the next 14 days, 2018-19 to 2020-21.

### 11.3 DARKO+ v2 (#812)

DARKO's own form: a Kalman filter per box statistic, boosted trees from filtered skills to
impact (box DPM), then a decayed RAPM centred on box DPM.

- **Filter:** the replica's 13 statistics, relative to the previous season's league rate, from
  1996-97. Settings maximise one-step likelihood on 2008-09 to 2017-18.
- **Starting state:** debut rates from draft slot, age and height, fitted on debuts through 2017-18.
- **Ageing:** a smooth yearly drift by age for each statistic, refit before each season from
  earlier pairs of seasons.
- **Shocks:** extra process variance on return after three or more missed team games that were not
  a coach's decision, and when a player changes team or the last five games' minutes differ by
  more than ten from the twenty before. Each statistic keeps a shock only if it improves
  likelihood. Coach's-decision data starts in 2013-14.
- **Box DPM:** the replica's tree settings. Training rows are season-end skills against prior-free
  RAPM over that season and the two before it, for seasons before the one served.
- **Known difference:** the replica's filter used absolute rates and its history starts in 2018-19.

| Arm | Filter | Box DPM inputs | Half-life and O/D penalties |
| --- | --- | --- | --- |
| `native_replica` | no ageing or shocks, history from 2018-19, common start | 13 skills, age, experience, uncertainty | 730 days, 6,000/12,000 |
| `data_refresh` | history from 1996-97, rookie start | adds tracking, matchups and lagged Synergy, shot splits and hustle | same |
| `ageing` | adds ageing | as `data_refresh` | same |
| `shocks` | adds ageing and shocks | as `data_refresh` | same |
| `oncourt` | as `data_refresh` | as `data_refresh` | tuned: {365, 730, 1,460} days × {3, 6, 12, 24 thousand}² |
| `full` | as `shocks` | as `data_refresh` | same grid, tuned separately |

Tuning is by error on actual points over the next seven days, 2018-19 to 2020-21.

### 11.4 OpenRAPM+ v2 (#815)

OpenRAPM's own form: offence and defence read from two fits with different luck-adjusted responses,
a boosted box prior trained on career RAPM and never applied by a model that saw the player, and
prior scales estimated inside a single-season ridge.

- **Prior:** labels are career RAPM (penalty 40,000) on seasons from 2003-04 to the one before, with
  the penalty's shrinkage undone on both sides above 4,444 possessions; the replica does so on
  defence.
  Rows are careers, one- to three-season chunks and the first quarter and half of seasons. Three
  bags of five player-disjoint folds. A served row is last season plus this season to date.
- **Scales:** the mean of up to eight past seasons' fitted scales until a quarter of the season,
  moving to the fitted scale by three quarters.
- **Responses:** offence removes free-throw luck; defence also removes 75% of three-point luck.
- **Not rebuilt from the replica:** the second "Box Adj" prior, the post-fit shrink, player weight
  and the last-two-seconds luck exception. The replica stays the comparator for those.

| Arm | Change from the arm it builds on |
| --- | --- |
| `native_replica` | box features only; 13,037 on both sides; this season's possessions |
| `data_refresh` | adds tracking, matchup and lagged Synergy, shot-split and hustle inputs to the prior |
| `responses` | `data_refresh` with the share of three- and two-point luck removed on each side chosen from {0, 25, 50, 75, 100%}, one at a time |
| `window` | `data_refresh` with this season only or a {365, 730, 1,460}-day half-life, and penalties {3, 6.5, 13.037, 26 thousand} per side within a factor of about two of each other |
| `adaptive` | `window` with the penalty scaled by ((career possessions + 2,000) / 10,000)^g, g in {−0.5, −0.25, 0, 0.25, 0.5} |
| `hierarchical` | `adaptive` with the chosen responses and current-season team effects, penalty {500, 2,000, 8,000, 32,000}; a player carries a fifth of his team's effect |

Tuning is by error on actual points over the next seven days, 2018-19 to 2020-21.

### 11.5 EI+ v2 (#816)

EI's own form: context fitted alone on a fixed trailing window and removed, the box prior of the ten
players offset, then a ridge on the remainder. Rows in the window have equal weight.

- **Replica box prior:** raw rates over last season and this one, trained on prior-free RAPM over
  the same two seasons, for windows ending before the served season.
- **Known differences:** the context stage also has playoff and season terms.

| Arm | Box prior | Window and penalties |
| --- | --- | --- |
| `native_replica` | as the replica | 730 days, 8,000/8,000, refit daily |
| `data_refresh` | adds what tracking, matchups and lagged season data explain, and a rookie prior from draft, age and college | same |
| `forward` | trained to predict the *next* season's RAPM from the decayed career line, age and experience, with pre-NBA inputs for new players; keeps the tracking part | same |
| `window` | as `data_refresh` | tuned: {365, 730, 1,095, 1,460} days, flat or linearly tapered, {2, 4, 8, 16 thousand} per side within a factor of two |
| `weekly` | as `data_refresh` | as `data_refresh`, refit every seven days |
| `full` | as `forward` | same grid as `window`, tuned separately |

Tuning is by error on actual points over the next seven days, 2018-19 to 2020-21.

### 11.6 PULSE+ v2 (#817)

PULSE's own form: a cross-fitted stack of ridge and three boosted-tree models gives a box prior,
and a joint Kalman filter tracks each player's deviation from it.

- **Prior target:** RAPM over all earlier seasons from 2003-04, weights halving every two seasons,
  penalties 3,000/4,500. A player needs 1,000 possessions on each side to be a training row.
- **Prior inputs:** box rates per 100 possessions, minutes and volume, relative to the previous
  season's league and decayed with a 365-day half-life. Players under 250 decayed minutes move
  toward a debut-class value.
- **Filter:** actual points, one update per game day over every player's full covariance. Cross-player
  covariance is dropped between seasons. Settings maximise one-step likelihood on 2016-17 to 2020-21,
  with filtering from 2014-15.
- **Events:** a trade is dated by the player's first game for the new team. A role change is the last five
  games' minutes differing by more than ten from the twenty before. Both act on later days only.
- **Known differences from the replica:** decayed inputs instead of a flat three-season window, the
  prior's daily refresh continues in the playoffs, and playoff and score-state context terms join the
  home term.

| Arm | Prior | Filter settings |
| --- | --- | --- |
| `native_replica` | box stack, one debut value | the replica's fitted values |
| `data_refresh` | adds tracking, matchups and lagged season data, and a rookie prior from draft, age and college | same |
| `luck` | as `data_refresh` | the replica's, on points with free-throw and three-point luck removed; observation variance scaled to match |
| `events` | as `data_refresh` | the replica's plus a partial reset and extra variance after a trade, and extra variance after a role change |
| `full` | as `data_refresh` | both, with starting variance, summer jump, daily drift and a pull toward the prior refit too |

Grids: starting variance {0.5, 1, 2, 4}², summer jump {0, 0.1, 0.3, 0.9}², daily drift
{0, 0.0003, 0.001, 0.003}²; summer pull {0, 0.1, 0.25, 0.5, 0.75}, 30-day pull {0, 0.01, 0.03, 0.08, 0.2};
trade reset {0, 0.25, 0.5, 0.75, 1}, trade variance {0, 0.1, 0.3, 1, 3}, role variance
{0, 0.05, 0.15, 0.5, 1.5}. The search is one setting at a time from the replica's values. 

**Preview before this lock** (likelihood on 2016-17 to 2020-21 only; no development score). On the
new data the replica's three variances beat every alternative in the grid. Any pull toward the prior
also lost: 3.2 log-likelihood units at 1% per 30 days and 3.5 at 10% per summer, and more beyond. So
long-run anchoring does not beat the replica's responsiveness, and neither gets an arm of its own.

### 11.7 LEBRON+ v2 (#818)

LEBRON's own form, following the scored `lebron-classic` configuration: archetypes, box rates padded
toward the archetype's average, the published boxPIPM weights, then RAPM on this season's possessions
shrunk toward that prior.

- **Luck:** two targets in one fit. Offence uses threes and free throws at the shooter's expected
  rate. Defence uses the defending team's usual opponent rate from earlier days.
- **Archetypes:** 12, by k-means with soft membership, refit each season on the three ended seasons
  before it. Padding for each archetype and rate is fitted to predict the second half of a season
  from the first.
- **Penalty and level:** 3,000 on each side, with a 30-day scoring level, as in the replica.
- **Known differences from the replica:** archetypes come from box rates and height instead of
  play-by-play shot types, and a start is a top-five minutes game.

| Arm | Box prior | RAPM |
| --- | --- | --- |
| `native_replica` | published weights, this season's rates | this season; 3,000/3,000 |
| `data_refresh` | published weights on rates decayed over 365 days; archetypes add lagged play types and the shares of shots taken with no dribbles and with seven or more, with six defensive archetypes for defence; a rookie line for new players | same |
| `roles` | offence and defence weights refit separately, with archetypes and archetype-by-rate terms; tracking on what they miss; low-evidence players shrink to a fitted replacement level | same |
| `lineup` | as `data_refresh` | adds game context and six nonlinear lineup terms (spacing, usage, size and rim protection) |
| `pooled` | as `data_refresh` | tuned: this season only, or {365, 730, 1,460}-day decay; {1, 2, 4, 8 thousand} on each side |
| `full` | as `roles` | `lineup` terms, with the `pooled` grid tuned separately |

Refit labels are single-season RAPM on LEBRON's own luck targets, for seasons before the one served.
Tuning is by error on actual points over the next seven days, 2018-19 to 2020-21.

### 11.8 BPM+ v2 (#813)

BPM's own form, per team and season to date: estimate position and offensive role from the box score,
weigh per-100 rates by position and role, shift each team to its schedule-adjusted rating with the lead
correction, then regress low-minute players. **A served rating uses box scores and team results only.**
Possessions with lineups teach the refit weights on ended seasons and never enter a served rating.

- **Learning weights:** each ended season's possessions give a likelihood for the weights, with every
  player's lineup residual integrated out. The refit is pulled toward the published weights. The
  pull (five values) and the memory of label seasons (half-life 2, 4, 8 seasons or none) are chosen
  before each season on the three seasons before it.
- **Physical and role terms:** height, height with threes, blocks, assists and defensive rebounds, age,
  age past 27 squared, height with role, and role with assists. Weight is not in the data.
- **Known differences from the replica:** height stands in for listed position; the average lead uses
  the panel's margin, capped at 20.

| Arm | Weights | Past and team target |
| --- | --- | --- |
| `native_replica` | published | last season's rating by the published low-minute rule; raw team target |
| `data_refresh` | published | 300 minutes of a decayed multi-season rating (half-life one season), a new-player line, team target padded toward last season |
| `memory` | published | tuned: {150, 300, 600, 1,200, 2,400} minutes, half-life {0.25, 0.5, 1, 2} seasons, floor {300, 900, 1,800} minutes |
| `era` | refit | as `data_refresh` |
| `physical` | refit with physical and role terms | as `data_refresh` |
| `full` | as `physical` | as `memory`, tuned separately |

### 11.9 ARC+ v2 (#813)

ARC's own form: expected box value (EBV) prices each action in eight channels, and one solve finds both
what a point of EBV is worth on the court for each side and each player's lineup residual.

- **EBV:** the frozen per-game channel values, priced with an earlier season (2022-23 from 2023-24 on).
  They cover 18 seasons from 2005-06; 2011-12, 2013-14 and 2017-18 are missing.
- **Replica settings:** box and lineup half-lives of 1.5 seasons, 4,000 possessions of padding,
  penalties 2,000/8,000.
- **Known difference:** worth is refit in every daily solve, where the replica froze it before 2023-24.

| Arm | Box value | Settings |
| --- | --- | --- |
| `native_replica` | common worth per side | the replica's |
| `data_refresh` | adds a new-player line that fades with evidence | same |
| `channels` | each channel has its own worth, held near its side's | same |
| `no_shot_luck` | defensive shot making counts blocks only, not opponents' accuracy | same |
| `calibrated` | as `data_refresh` | tuned one at a time: box half-life and lineup half-life {0.75, 1.5, 3, 6} seasons, padding {0.5, 1, 2, 4, 8 thousand}, penalties {1, 2, 4, 8, 16 thousand} per side |
| `full` | `channels` and `no_shot_luck` together | same grid, from `calibrated` |

### 11.10 PIPM+ v2 (#819)

PIPM's own form, which is not a lineup regression: luck-adjusted on/off and on-court average ratings on
both ends, shrunk by the square root of minutes, summed with a box prior by fixed weights, regressed at
low minutes, then shifted so each team adds up.

- **Luck:** as published. Teammates' free throws at their usual rate, teammates' threes part of the way,
  opponents' shooting at the team's usual rate. The player's own shots are never adjusted.
- **Learning weights:** as in BPM+, but numbers from one season meet only the next season's possessions,
  so an on/off number never explains the possessions it came from. The pull toward the published
  weights {0.1, 1, 10, 100} is chosen on the three seasons before each served season.
- **Known differences from the replica:** possessions split by a substitution count by share, and a start is
  a top-five minutes game.

| Arm | Weights | Pooling and low minutes |
| --- | --- | --- |
| `native_replica` | published | this season; 350/450 minutes of last season's rating; raw team target |
| `data_refresh` | published | adds a new-player line and a team target padded toward last season |
| `refit` | learned | as `data_refresh` |
| `recency` | published | tuned: numbers pooled over seasons with half-life {0.35, 0.7, 1, 2}, and {0.5, 1, 2, 4} times the published minutes |
| `full` | learned | same grid, tuned separately |

BPM+, ARC+ and PIPM+ are tuned by error on actual points over the next seven days, 2018-19 to 2020-21.
BPM+ and PIPM+ have no posterior: their ratings carry no standard deviation. ARC+ reports an
approximate one that ignores overlap between lineups.

### 11.11 Ensemble v2 (#814)

The first ensemble averaged margins that had each already been through the game head. This one
blends the members' player ratings and runs the common head once on the blend.

- **Members:** each family's selected v2 variant from its saved ratings. A family that did not
  advance stops the run. No BIL rating, market input or published rating enters.
- **Core6:** EPM, xPM, DARKO, OpenRAPM, EI, PULSE. **All ten** adds LEBRON, BPM, ARC, PIPM.
- **Refits:** weekly, on games finished before the week's first game day.

| Mode | Weights |
| --- | --- |
| `equal` | the same for every member |
| `family_balanced` | equal across three groups, then within them: prior plus lineups (EPM, xPM, DARKO, OpenRAPM, EI, PULSE, LEBRON, ARC), box only (BPM), on/off (PIPM) |
| `ridge` | Bayesian regression of possession points, net of game context, on the members' lineup sums; normal prior around equal weights; weights may be negative |
| `constrained` | the same posterior, maximised over nonnegative weights that sum to one |
| `stacking` | nonnegative weights that maximise the log score of the mixture of member game forecasts, uniform Dirichlet prior; applied to the ratings |
| `context` | `ridge` plus a second set of weights for games early in a season: the two teams' average game number is 20 or less |

- **Prior strength:** `ridge`, `constrained` and `context` take the standard deviation from
  {0.01, 0.03, 0.1, 0.3, 1.0} with the highest marginal likelihood each week. `stacking` takes 10,
  100 or 1,000 prior games by log score on weeks already forecast.
- **Starting point:** equal weights until 20,000 possessions, or 100 games for `stacking`.
- **Context and noise:** possession context effects and the noise level come from seasons before
  2021-22.
- **Choice:** the all-ten mode with the lowest development RMSE. Core6 is a comparison and cannot
  be selected. Stress is report-only.
- **Development caveat:** members were themselves chosen on all of development, so development
  scores of any blend are slightly favourable. The run reports the cost of choosing members
  walk-forward instead.
- **Reported:** error and signal correlations, leave-one-family-out changes, weight movement,
  negative weights, calibration slope, and paired stress differences against Ten on the common
  head, v10, the first ensemble and equal weights.
- **Locked for #781:** the selected signal, weekly weights, blended ratings and prediction hashes.

### 11.12 Corrections after the Core6 review

An independent review of the Core6 code (2026-12-21) found errors. They were fixed before
OpenRAPM, EI, PULSE, LEBRON, BPM, ARC, PIPM or any blend had a score. xPM and DARKO had been
scored and are rerun; their first results stay in the report. No grid or arm changed.

| Family | Error | Fix |
| --- | --- | --- |
| DARKO | a pick's starting age came from the season he later debuted | age at the draft |
| DARKO | the summer pull towards average did not shrink the variance | variance is scaled by the square of the same factor |
| DARKO | role changes could trigger after 15 games | after 25, as section 11.3 says |
| OpenRAPM | each side's fit used the other fit's prior scale | each response keeps its own pair of scales |
| OpenRAPM | part-season training rows held full-season tracking | tracking stops on the same day as the box rows |
| OpenRAPM | later debuts could move players between folds | folds come from the player id |
| PULSE | players who never returned in a season stopped drifting | everyone drifts by the same rule |
| xPM | reported uncertainty used the last season's stack weights | each season's own weights |
| All | a height could come from a later roster | a height counts from its first listed roster |

EPM and EI use none of this code. LEBRON and BPM take the dated heights too.

### 11.13 Corrections after the ensemble review

A second independent review (2026-12-21) covered LEBRON, BPM, ARC, PIPM and the ensemble. LEBRON, PIPM and
the ensemble had been scored, so they are rerun and both sets of numbers are reported. No grid, arm or
selection rule changed.

| Part | Error | Fix |
| --- | --- | --- |
| LEBRON | memberships and targets used to fit padding came from the whole season | both come from the first half; the archetypes themselves are still fitted on whole ended seasons |
| LEBRON | the replacement padding was chosen on seasons its weights had been fitted to | each season is forecast by weights from the seasons before it, still described with the served season's archetypes |
| PIPM | on a possession split by a substitution, a player's own shot counted in full against his part of the possession | his shot is credited by the same share |
| Ensemble | `stacking` stopped after 2,000 steps, short of the best weights when members are alike | a Newton solve that must converge |
| Ensemble | `context` learned its early weights from every game on a day with any early game | early games only; dated ratings leave the shift out |
| Ensemble | Core6 could be selected by a command-line option | it never can |

One finding was not adopted. OpenRAPM trains its box prior on older seasons using heights listed any time
before the served season, not before each training row. Those heights are known before the ratings are
served. No player's height first appears after his first roster listing.
