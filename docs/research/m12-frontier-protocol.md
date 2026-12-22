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
- **BIL Pure (#780–#782):** at most six prespecified changes to v10 in total.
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

The maintainer rejected the shared wrapper of section 10 as a family upgrade. It stays as the
"v1 wrapper" comparison. Each family is now refit inside its own estimator. Each family's
grid is added below and committed **before** that family is scored.

**Stress exposure.** v1 and v10 stress results were already seen when this was written, so no
stress number here is a clean holdout.

**Common rules.**

- **Data:** the panel xRAPM v10 reads, `panel-cache-v2` from 2014-15 (hash-verified), with
  split-stint lineup shares, v10's context columns, its blowout-leverage weight and its
  luck-adjusted target. Player information uses the as-of sources in
  `bil.models.plus2.features`.
- **Clocks:** ratings refit at every game day from earlier possessions. Priors are recomputed
  weekly. Box-prior labels come from earlier seasons only.
- **Settings** (penalties, half-lives, decays, noise terms) are chosen walk-forward on 2013-14
  to 2020-21, all before development. They count as part of their variant.
- **Arms per family:** the sealed replica; the v1 wrapper's selection; `native_replica`, a
  rebuild of the replica's structure that checks the engine and is never selectable;
  `data_refresh`, the replica structure with richer data; and at most four method variants.
- **Selection:** the development-only advance rule of section 5. Stress is scored once, for
  the replica, v1 wrapper, native rebuild, data refresh and selected variant.
- **Scorecards:** the common game head (`m12_frontier`) and the player possession scorecard.

### 11.1 EPM+ v2 (#810)

Replica structure: box prior, informed RAPM, half-life 365 days, penalties 4,000/4,000.
Skill decays and padding are tuned on next-game prediction, 2013-14 to 2016-17.

| Arm | Prior features | Fit |
| --- | --- | --- |
| `native_replica` | per-36 box rates, age, experience | 365 days, 4,000/4,000 |
| `data_refresh` | box rates plus tracking, hustle, matchups, last season's Synergy and shot splits, NCAA, combine, draft | same |
| `skills` | Estimated Skills, bio | same |
| `skills_tierf` | Estimated Skills, bio and the richer blocks | same |
| `skills_tierf_od` | same | O and D penalties from {1,2,4,8,16} thousand and half-life from {180, 365, 730}, by next-week possession error 2017-18 to 2020-21 |
| `skills_tierf_od_luck` | same | same, on the luck-adjusted target |
