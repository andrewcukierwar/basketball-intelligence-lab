# PULSE: methodology specification and unknowns register (M11b.1, #358)

**Status:** Specification only; nothing is implemented yet. This document fixes, before any fitting:
- the Season PULSE and Current PULSE estimands;
- how BIL inputs map onto them, and the as-of clocks;
- the Kalman covariance design, sized to the 16-GB host;
- the optional-dependency policy;
- the unknowns and the architectural exit gate;
- the #361 evaluation.

[ADR-0057](../DECISIONS.md#adr-0057--pulse-architectural-reference-and-use-of-published-pulse-values) records the decisions.

**Amended at #475 (2026-12-09).** The amendments follow the #360 synthetic-gate failure and the M11b adversarial review. They were made before any Season PULSE v2 rebuild, real-data θ fit or 2023+ scoring. [ADR-0064](../DECISIONS.md#adr-0064--pulse-amendments-after-the-360-gate-failure-exact-block-filter-mle-and-season-pulse-v2) records them.
- **θ:** exact block-filter MLE replaces the diagonal-filter MLE (§3.6).
- **Kalman filter:** no variance cap in any filter (uniformly uncapped drift and re-entry), and a playoff log-likelihood mask (§3.6, §3.7).
- **Synthetic gate:** an upgraded gate (§3.7).
- **Rolling prior:** a resolved definition (§3.5).
- **Season PULSE v2:** target, training-weight, feature-centering and prior-centering fixes (§3.2–§3.4).

Superseded text has been replaced inline, so each section states the rule now in force. The ADR keeps the history.

**Labels:**
- **Documented:** stated in C1 or C2.
- **Inferred:** a reading of indirect or ambiguous evidence.
- **Experimental:** a BIL test arm.
- **Original:** a BIL choice where the sources are silent.
- **Unknown:** not published.

Nothing here may be fit, selected, tuned or calibrated against published PULSE ratings, projections or benchmark tables (ADR-0057). The project plan's rules 1 and 5 apply to PULSE outputs as they do to EPM, LEBRON, PIPM, BPM and xPM.

This is an **architectural** replication. CourtSignal publishes a method write-up, with no code and no feature or hyperparameter tables. BIL builds each mechanism on its own data. Every undisclosed parameter is fit on data before 2023-07-01, and the distinctive mechanisms are tested by preregistered ablation (§5 exit gate, §7).

## 1. Sources

| ID | Source | Used for |
| --- | --- | --- |
| C1 | [CourtSignal research page](https://courtsignal.net/research). The page renders the Markdown file `https://courtsignal.net/data/research-page.md` (SHA-256 `35c8c15404ee5f8769b4cdf689fc7afd6b8571ad8ee1806be86bdda0feec09c4`, 11,886 bytes). Retrieved 2026-12-08. | Both estimands, the stint design, the four-model prior, the long-run target, cross-fitting, the REML lineup regression, the Kalman filter, the MLE period and the stated caveats |
| C2 | [`https://courtsignal.net/data/catalog.json`](https://courtsignal.net/data/catalog.json) `methods` block (SHA-256 `7184e5a35f6c7d1685a9a45e4a98529b1e77df3b4ee2be7d5c1bc86a73409ccc`). Retrieved 2026-12-08. | The 15 box inputs; the earlier write-up's lineup-update penalties (3,000 offense, 4,500 defense, 300 home); the "PULSE prior + lineup update" decomposition |
| C0 | `https://courtsignal.net/robots.txt` (`User-agent: *` / `Allow: /`, SHA-256 `f187e75f…`) and `sitemap.xml` (SHA-256 `bbe3c3b7…`). Retrieved 2026-12-08. | Access policy (ADR-0057) |

**Retrieval (2026-12-08).** The lead read each file once. The site is a client-rendered app. The method text was found as C1 through the `ResearchView` chunk's `fetch` of `/data/research-page.md`. No terms-of-use page exists: `/terms`, `/about` and `/privacy` return 404, and the sitemap lists none. No player rating, leaderboard, benchmark JSON, projection or findings file was downloaded. Values that live only in those files are **Unknown**.

**C1 and C2 disagree.**
- C2's `methods.pulse` describes "Ridge model of nine-year normal RAPM from one season of 15 per-100 box inputs" and "one joint score-conserving lineup-stint ridge fit … 3000 offense, 4500 defense, and 300 home penalties".
- C1 describes a four-model stack, a target with a two-season half-life, and REML penalties of 12,200 to 74,000.
- C1 is the current write-up. C2's own `catalog.models` note ("Statistical stack prior updated with one season of lineup evidence (REML penalties)") agrees with C1; only its `methods` block is older. **BIL follows C1.** It uses C2 only for:
  - the input list, as a floor for C1's broader description;
  - the 3,000/4,500/300 penalties. C2 gives these for its earlier lineup update, and C1 calls "3,000 to 4,500" the penalties "of a plain RAPM". BIL uses them as the plain-RAPM penalties of the long-run target (§3.2) and of `prior-zero`. This use is **Inferred**.

## 2. Estimands

C1: "Season PULSE measures season credit… Current PULSE measures expected impact." Ratings are "a player's contribution to point margin per 100 possessions … Offense is points added per 100 possessions. Defense is points prevented. Net is offense plus defense." **Documented.**

- **`o`, `d` and `net = o + d`.** In points per 100, positive is good on both sides, and zero is a league-average player (Documented). Each side is possession-weighted centered at zero: per season for Season PULSE, per date for Current PULSE (§3.8). This is Inferred from "Zero is a league-average player".
- **Season PULSE (season t).** End-of-season credit from season t's regular-season stints and box rates, pulled toward a cross-fitted stacked box prior. It is a retrospective rating, not as-of. M11 scores it only in **season-ahead use**: the season-t rating is held for every date of season t+1. This is C1 §2.6's external benchmark, "Each rating of season t predicts the games of season t+1."
- **Current PULSE (date *d*).** The rolling box prior plus the Kalman lineup deviation, both from games strictly before *d*. "It updates after every game date." **This is the primary M11 estimand.**
- **Primary configurations:**
  - `season_pulse`: §3.1–§3.4, four-model stack, cross-fitted, REML penalties.
  - `current_pulse`: §3.5–§3.7, rolling prior from the `season_pulse` stack, active-cohort block Kalman with MLE θ.
  - Every other arm is an ablation (§7).

**Out of scope:**
- C1 §4 wins projections and §5 draft model; the draft model is used only as a disclosed gap (§3.5 rookies).
- C1 §2.5 within-season credit checks: game credit, within-game and absence. The M11 harness has no equivalent split-half view.
- C1 §3.2's 28-day forecast windows. M11's views replace them.
- The pre-2004 history: C1 starts in 1996-97, and BIL's canonical rows start in 2004-05.
- The 1995-96 PIPM start values.
- Playoff PULSE and the "talent" and component models (C1 §6).

## 3. Pipeline specification

### 3.1 Stint panel (Season PULSE and the Kalman filter)

- **Rows.** BIL canonical model rows with five offense and five defense players (#314 sources, as used by `bil.models.xpm.rapm.load_rows`). They cover regular season and playoffs, garbage time included. C1: "every possession, including garbage time, and a home-court term." **Documented.**
- **Season PULSE** uses regular-season rows only. **Documented:** "every regular-season game." The Kalman filter (§3.6) reads regular-season and playoff rows in date order. **Inferred:** "reads every stint in date order."
- **Stint.** A maximal run of consecutive rows in one game with the same sorted ten-player set. Each stint gives two directed observations, one per team on offense, with n possessions and y points (**Inferred**; the stint definition is C1's). The ridge fits of §3.4 run on possession rows, which gives the same normal equations as stint aggregation with possession weights.
- **Points.** `model_points`, the unadjusted actual points (C1: no luck adjustment, "None of them predicted better").
  - Technical and flagrant free throws are already outside `model_points` (xPM specification §3.2), which satisfies C1's exclusion.
  - C1's "Every game reconciles with its official final score, or we leave it out" maps to BIL's existing canonical verification (#171). No new reconciliation is added.
- **Home term.** `offense_home` is +1, −1, or 0 at neutral sites, as in `xpm-possessions-v2`.
- **Coverage (BIL).** Canonical seasons are 2004-05 to 2025-26, except that 2011-12, 2013-14 and 2017-18 have no canonical rows. In those seasons Season PULSE is the prior alone (flag `prior_only_season`), and the Kalman filter applies drift only (§3.6).

### 3.2 Long-run RAPM target

C1: "The models learn to predict a long-run RAPM. The target pools every earlier season, with weights that halve every two seasons. Training is walk-forward: the models that rate season t learn only from seasons before t." **Documented**.

- **Parent t.** One plain multi-season ridge RAPM, R⁽ᵗ⁾, is fit on the regular-season canonical rows of all seasons k < t, with row weight ω_k = 0.5^(j_k/2).
  - j_k is the number of canonical seasons strictly between k and t. The most recent canonical season before t has j = 0.
  - **Amended at #475 (Original).** v1 used calendar distance, ω_k = 0.5^((t − 1 − k)/2). Under that rule the missing canonical seasons (2011-12, 2013-14, 2017-18) removed weight that no other season replaced. For example, parent 2014's target had only 1.81 effective seasons. Counting canonical seasons keeps the two-season half-life over seasons that have stints.
  - Penalties are λ_O = 3,000 and λ_D = 4,500. The home coefficient h is penalized toward 0 with λ_h = 300. All three are **Inferred** from C2's penalties and C1's "plain RAPM" range.
  - There is one unpenalized intercept per season.
- **Training rows.** Player-seasons (i, k) with k < t and at least 100 regular-season minutes in season k. Box-only seasons are included. For features, box-log seasons before 2004-05 are included back to the first `BOX_PINS` season.
  - The target for every row of player i is R⁽ᵗ⁾_i (o and d separately). The target is the player's long-run level, not his season-k value; this reading is **Inferred** from "long-run".
  - **Exposure.** E_i is player i's possessions in R⁽ᵗ⁾'s weighted fit, Σ_k ω_k·n_ik.
  - **Minimum exposure (amended at #475, Original).** Rows are kept only for players with E_i ≥ 1,000. Below that, the fixed-penalty ridge shrinks R⁽ᵗ⁾_i most of the way to zero. Such rows teach the box models a shrunken scale, not a player's level. In `pulse-season-v3`, 43% of parent 2023's rows had E_i < 1,000.
  - **Row weights (amended at #475, Original).** Each player has a total weight budget of min(E_i, 10,000), shared among his kept rows by recency:

    w_ik = min(E_i, 10,000) · ρ_k / Σ_{k′ ∈ K_i} ρ_k′,  with ρ_k = 0.5^((t − 1 − k)/2)

    - K_i is the set of the player's kept rows.
    - ρ uses calendar distance because box logs cover every season.
    - Early parents use ρ = 1.
    - v1 gave every row the full min(E_i, 10,000). A 19-season veteran therefore carried 19 times the weight of a one-season player, mostly on old box lines that predict his current level poorly. Retired players also carried 28% of parent 2023's training weight. Under the new rule every player counts once, and his recent seasons dominate.
- **Early seasons.** C1: "For 1996-97 to 2004-05, which have too few earlier seasons, the models learn from every season except the one they rate." BIL applies the same rule to rated seasons with fewer than three earlier canonical seasons: 2004-05, 2005-06 and 2006-07.
  - For these parents, R is fit on every canonical season before 2023-07-01 except t, with ω = 1 and ρ = 1.
  - The training rows are player-seasons k ≠ t from before 2023-07-01.
  - They carry the `in_sample_parent` label. The label is carried into every output that uses these parents: Season PULSE for those seasons, the rolling-prior maps for dates in 2004-05 to 2006-07 (§3.5), and the Kalman residuals of those dates. Since #475 those dates are outside the MLE window (§3.6), so no in-sample-parent prior enters θ. They are excluded from pre-2023 daily diagnostics (§7).
  - **Documented rule, Original window.**
- **Data period.** Parents t ≤ 2022 follow the walk-forward rule. **Rated seasons 2023-24 to 2025-26 use the 2023 parent**, which is trained on k ≤ 2022 with R⁽²⁰²³⁾ from rows before 2023-07-01. C1 would refit each season; the frozen parent follows BIL's data-period rule (§4). **Original deviation.**

### 3.3 Cross-fitted four-model box prior

C1: "a ridge regression (weight 0.4) and three gradient-boosted tree models, LightGBM, XGBoost and CatBoost (0.2 each). Offense and defense have separate models." C1 also says: "We split the players into five groups and refit every model five times, each time without one group. A player's prior comes from the refit that left his group out." **Documented.**

- **Groups.** g(i) = int(SHA-256(decimal player_id), 16) mod 5 (**Original**). The groups are fixed for all parents.
- **Fits.** For each parent t, side s ∈ {O, D} and fold f ∈ {0, …, 4}, each of the four models is fit on the training rows with g(i) ≠ f. The prior for player i in any season rated with parent t is:

  p_s,i = 0.4·ridge + 0.2·lgbm + 0.2·xgb + 0.2·catboost

  using the fold f = g(i) models. The weights are **Documented** and fixed; they are not refit.
- **Features.** The model input for player-season (i, t) is computed from season t's regular-season box logs and canonical rows. **Inferred/Original:** C1 lists the categories "scoring, shot location, usage, turnovers, rebounding, blocks, steals and fouls", and C2 lists 15 inputs.
  1. **Box rates per 100 possessions.** pts, ast, tov, stl, blk, oreb, dreb, pf, fta, ftm, fg2a, fg2m, fg3a and fg3m (14 rates). A player's possessions in a game are his minutes ÷ (team minutes / 5) × the team's box-log possessions in that game, which handles overtime.
     - C2's 15th input, "fouls drawn", is not in BIL's box logs (`bil.features.box.COUNT_FIELDS`). It is **omitted (Original)**.
  2. **Shot location.** The shares of field-goal attempts by shot-detail `SHOT_ZONE_BASIC`: restricted area, paint (non-RA), mid-range, corner 3 and above-the-break 3. These are built as in `bil.models.lebron.roles`. They are missing when shot detail is absent.
  3. **Usage and volume.** `usage_per_36` (as in `bil.models.xpm.features`), the minutes share of team minutes, and log(1 + possessions).
  4. **Context.** C1: "the numbers of his teammates and opponents". This is the on-court possession-weighted mean of teammates' and of opponents' season box rates (item 1). As amended at #359 (below), it uses box-log co-appearance in every season, not canonical rows. This block has 28 features, and the full input has 50 (14 + 5 + 3 + 28).
  5. **Lineup-regression inputs.** C1: "small lineup regressions on specific outcomes, such as the expected points of the shots a player's lineups allow". **Unknown and omitted (Original).** BIL has no shot-quality model in this pipeline. The omission is recorded as a gap.
- **Season centering (amended at #475, Original).** All rate and share features are centered on the league in the row's own season. Each column has the possession-weighted mean of that season's feature players subtracted, with NaN skipped. This covers:
  - the 14 box rates, the five shot-zone shares and usage;
  - the 28 context features, centered by the season mean of the same column.

  The volume features (minutes share and log possessions) are not centered.
  - Under v1, raw rates carried era drift. For example, league fg3a per 100 rose from 2.92 to 6.48 between 2004 and 2022. The GBDTs could therefore use teammate and opponent rates as era identifiers, which correlate with how far the target was shrunk. In v3, context features supplied 31% of the defense LightGBM gain.
  - Centering removes the era level and keeps a player's position within his era. The rolling prior is centered the same way, as of each date (§3.5).
- **Missing values.** The three GBDTs receive NaN natively. The ridge receives the parent's training mean plus a missingness indicator for each feature group.
- **Hyperparameters.** These are **Original** and fixed; no search beyond the ridge α. Features are standardized on the fold's training rows (ridge only). seed = 2023.
  - **Ridge:** α is selected per parent and side from {0.1, 1, 10, 100, 1,000, 10,000, 100,000} by player-grouped 5-fold CV inside the fold's training rows. The criterion is weighted MSE.
    - **Amended at #475:** the grid gained 10,000 and 100,000. In v3, the defense α hit the old ceiling of 1,000 in 4 of parent 2023's 5 folds. A selection on the grid edge is reported in the build.
  - **LightGBM:** 500 trees, learning_rate 0.03, num_leaves 15, min_data_in_leaf 50, feature_fraction 0.8, bagging_fraction 0.8, bagging_freq 1, lambda_l2 1, deterministic=true, num_threads 1.
  - **XGBoost:** 500 rounds, eta 0.03, max_depth 4, min_child_weight 50, subsample 0.8, colsample_bytree 0.8, lambda 1, tree_method "hist", nthread 1.
  - **CatBoost:** 500 iterations, learning_rate 0.03, depth 4, l2_leaf_reg 3, thread_count 1.
- **Low exposure (Original; centering amended at #475).** Players rated with m < 250 regular-season minutes get a shrunken prior: (m/250) · stack_c(x) + (1 − m/250) · r_s,c. The weight is continuous and reaches 1 at 250 minutes.
  - **Centering before the blend.** stack_c is the raw stack prior minus its possession-weighted mean over the rated season's feature players, using box-log possessions. r_s,c is the parent's centered rookie mean (§3.5).
  - v1 blended the uncentered stack with an uncentered rookie mean and centered afterwards. Because their baselines differed (stack weighted mean +0.52 O and +0.12 D; rookie mean −0.28 O and −0.19 D; final centering shift +0.87 O), a 0-minute player landed at about −1.15 on offense but −0.17 on defense. The O/D asymmetry was an accident of baselines.
- **Development diagnostics (amended at #475, Original).** The build reports each raw prior variant's weighted RMSE against two targets:
  - R⁽ᵗ⁺¹⁾, kept for continuity with #359;
  - **R_season(t)**, the plain one-season ridge RAPM of season t (λ = 3,000 and 4,500, zero prior, centered like the prior). R⁽ᵗ⁺¹⁾ shares 50–70% of its stints with the parent's own target R⁽ᵗ⁾, and all of them in a season after a missing canonical season. R_season(t) shares none with the training targets.

  Both use rated seasons 2008–2022 only. They are diagnostics, not selection rules.
- **Reproducibility.** Library versions are pinned (§3.9) and recorded in the manifest. A rerun on the same inputs must reproduce the priors to within 1e-9 for the ridge and bit-identical output for the GBDTs with one thread.

**Amended at #359 (Original, 2026-12-08, before any fit).** The changes below are implemented in `bil.models.pulse.features` and `prior`.
- **Context features.** They use box-log co-appearance in every season: the minutes-weighted season rates of teammates and of opponents in the games played. They do not use on-court canonical rows, so canonical and box-only seasons share one definition.
- **Usage.** It is measured per 100 possessions, not per 36 minutes.
- **Shot-zone shares.** They come from the LEBRON roles build's descriptive table (`lebron-roles-v4-aligned`), which pools the regular season and playoffs.
- **Sample weights.** They are rescaled to a mean of 1 before every model fit.
- **First rated season.** Training rows start with the first pinned box season, 2003-04.

### 3.4 Prior-informed stint ridge (Season PULSE)

C1: "For each season we fit one ridge regression to the stints. It pulls each player toward his prior instead of toward zero… We estimate it by restricted maximum likelihood (REML), separately for offense and defense. From 2006-07 on we use earlier seasons only… Seasons 1996-97 to 2005-06 … share one penalty per side … estimated on those seasons together." **Documented.**

- **Fit.** For season t with canonical rows, using regular-season possession rows r (y_r in points per 100 = 100 · points):

  min over (μ, h, o, d) of
  Σ_r (y_r − μ − h·home_r − Σ_{i∈O_r} o_i + Σ_{j∈D_r} d_j)² + λ_O Σ_i (o_i − p_O,i)² + λ_D Σ_j (d_j − p_D,j)²

  μ and h are unpenalized. C2's "score-conserving" constraint is **Unknown** and is not imposed.
- **REML.** The model is y − (Z_O p_O − Z_D p_D) = Fβ + Z_O u_O − Z_D u_D + ε, where:
  - the prior offset Z_O p_O − Z_D p_D is fixed;
  - u_s = rating − prior ~ N(0, τ_s² I) per player-season;
  - ε ~ N(0, σ²) per possession row, in per-100 units.

  Then λ_s = σ²/τ_s².
  - REML maximizes the restricted likelihood over (σ², τ_O², τ_D²), with β profiled. β is μ and h per season.
  - The optimizer is Nelder–Mead on the log parameters, stopping at a relative tolerance of 1e-6.
  - The starting point is the plain penalties λ = (3,000, 4,500), with σ² set to the pooled residual variance of the plain fit (**Original**). It does not start from C1's published REML ranges (§6).
  - **Penalty for season t from 2007-08 on (BIL's fourth canonical season).** The pooled REML over the three most recent earlier canonical seasons k.
    - Each season k has its own random effects, prior, μ_k and h_k.
    - Each season k uses the prior produced by its own parent k: the cross-fitted fold model for each player.
    - The window is **Original**: C1 says "earlier seasons only".
  - **2004-05 to 2006-07** share one pooled penalty per side, estimated on those three seasons together (**Documented** rule, BIL window).
  - **Evaluation seasons 2023-24 onward** use the 2023 parent's penalty: REML on 2020-21 to 2022-23.
- **Centering.** Possession-weighted means of o and of d over the season's players are set to 0. μ absorbs the shift.
  - **Amended at #475.** The same shift is applied to the prior. `season_ratings.parquet` reports `o_prior_centered` = prior − (the §3.4 rating shift for o), and `d_prior_centered` likewise, so that o = o_prior_centered + o_update and d = d_prior_centered + d_update hold exactly.
- C1 §2.3's published penalty ranges (12,200 to 74,000) are published fit outputs. They are reported beside BIL's REML estimates for context only, after the #361 freeze (ADR-0057).
- **Evaluation seasons.** Season PULSE solves for o, d, μ and h on 2023-24 and 2024-25 rows with frozen hyperparameters (parent, penalties). That is rating computation, not fitting, in the same sense as the Kalman state (§4).

### 3.5 Current PULSE rolling box prior

C1: "The prior uses his numbers from before the date, over the current season and the two before it, with older games counting less." **Documented.**

**Rewritten at #475 (2026-12-09, Original unless marked).** This version resolves v1's conflicts with the #359 feature amendment (§3.3) and makes every input strictly as of d.

- **Window and weights.**
  - For date d in season s, the inputs are a player's regular-season box-log appearances in seasons s−2, s−1 and s, dated before d.
  - Playoffs are excluded so the inputs match the regular-season training rows.
  - Each game is weighted by w_g = 0.5^((d − date_g)/365). The half-life is **Original**.
  - Every rate and share is a ratio of w-weighted sums. w_g factors as 2^(−d/365) · 2^(date_g/365), and the common factor cancels in every ratio. Each sum is therefore a difference of prefix sums of 2^((date_g − a)/365)·x_g, over games from the opener of s−2 up to d, with a the opener of s−2 so that the exponent stays small. No per-date refit is needed. The lower edge moves at each season boundary, so the prefix sums are taken per window, not over all history.
- **Box rates and usage.** The §3.3 per-100 rates use weighted counts over weighted possessions.
- **Shot zones.** Per-game regular-season field-goal attempts by `SHOT_ZONE_BASIC`, taken from the same pinned shot-detail files as `bil.models.lebron.roles`. The share is the weighted zone count over weighted attempts. It is NaN for players with no weighted attempts in shot detail.
  - The Season PULSE features use the roles table, which pools the regular season and playoffs (§3.3). The rolling prior counts regular-season games only, because a full-season table is not as of d. This mismatch is disclosed (§5).
- **Context.** Box-log co-appearance, as in the #359 amendment (§3.3), never canonical rows.
  - For each of the player's games g, c_g is the minutes-weighted mean, over his teammates (or opponents) in g, of their rolling rates as of date_g. That is each teammate's §3.5 rate from games strictly before date_g, over his own window.
  - A teammate with no earlier games has no rate and is skipped. If no teammate (or opponent) in g has a rate, c_g is undefined, and g is dropped from both sums of that context block. If every game is dropped, the feature is NaN.
  - The context feature at d is Σ_g w_g·min_g·c_g / Σ_g w_g·min_g over the player's games g before d.
  - Every quantity uses only games before d, so appending games leaves it unchanged.
- **Volume.**
  - Minutes share = Σ w_g·min_g / Σ w_g·team_min_g over the games he played.
  - **Possessions.** The feature is log(1 + 82 · Σ w_g·poss_g / max(T_i(d), 20)).
    - T_i(d) = Σ w_t over the league's team-games t, divided by the number of teams. The sum runs over team-games dated from the opener of season max(s − 2, f_i) up to d, where f_i is the player's first box season.
    - T_i(d) is the weighted number of games an average team has played in the part of the window the player could have played.
    - The floor of 20 weighted games keeps a debutant's first games from being scaled up to a full 82-game volume.
- **Season centering, as of d.** Each rate, share and context column is centered on the possession-weighted mean of that column at d, as in §3.3. The mean is taken over every player with weighted possessions in the window, using the weighted possessions, so it is as of d.
- **Low exposure.** The §3.3 shrinkage applies, with m = Σ w_g·min_g. The stack is centered before the blend (see Centering below).
- **Train/apply mismatch.** The models are trained on single-season rows and applied to three-season weighted inputs. This is disclosed in §5.
- **Map.** The rolling inputs go through the §3.3 stacked models of the dated parent for season s, using the fold that excludes g(i).
  - The parent is parent s for s ≤ 2022, and parent 2023 afterwards.
  - The parents are the Season PULSE v2 parents (`pulse-season-v4`, #476).
  - **Inferred:** C1 speaks of "prior maps" per season ("ratings before 2005-06 use the 2005-06 prior maps") and calls its settings "interim until a refit on the cross-fitted prior".
- **Arms.** The primary map is the four-model stack. The `current-ridge`, `current-lgbm` and `current-ridge-lgbm` arms (§7) apply the same inputs to the ridge, to LightGBM, and to ridge 0.4 + LightGBM 0.2 renormalized.
- **Rookies and players with no earlier games.** The prior is the parent's centered rookie mean r_s,c, per side.
  - r_s is the possession-weighted mean of rookies' first-season **plain one-season RAPM**, with λ = 3,000 and 4,500 and zero prior, as in `prior-zero`.
  - **Amended at #475.** Each season's plain fit is first centered at its possession-weighted zero, using canonical exposure. This puts r_s,c on the same zero baseline as the centered stack.
  - The rookies are those whose first season is one of the parent's training canonical seasons.
  - r_s does not depend on Season PULSE, so it is well defined for the in-sample parents as well.
  - This is **Original**. C1's draft model is out of scope and recorded as a gap.
- **Centering (amended at #475).** The centering weights are the current season's box-log possessions before d. At the opener they are the previous season's box-log possessions; box logs cover the seasons that have no canonical rows. The steps are:
  1. The raw stack prior is centered over the active players (possession-weighted mean 0).
  2. The low-exposure blend with r_s,c is applied.
  3. The blended prior is centered again with the same weights.

  So the prior that enters the Kalman response (§3.6) has a possession-weighted mean of exactly 0 at every d. A nonzero mean would bias z by five times that mean on each side, and μ_d cannot absorb it.

### 3.6 Stint-level Kalman filter (Current PULSE)

C1: "A Kalman filter tracks the deviation: it reads every stint in date order, compares the points scored with what the ratings predicted, and moves the ten players on the floor toward the result. Players it knows less about move more. Between dates … The filter allows for this by adding some uncertainty before each update. We fit the size of that drift, and the filter's other settings, by maximum likelihood… We do not tune them on forecast error." **Documented.** C1 fits on 2005-06 to 2017-18. "The filter runs once, from opening night 1996-97 to today."

- **State.** The state is δ = (δ_O,i, δ_D,i) for every tracked player, with covariance P. The rating is o_i(d) = p_O,i(d) + δ_O,i, and the same for d. δ is the deviation from the current prior (**Inferred**).
- **Observation for directed stint s** on date d, with offense set O, defense set D, n possessions and y points:
  - z_s = 100·y/n − μ_d − h·home_s − Σ_{i∈O} p_O,i(d) + Σ_{j∈D} p_D,j(d)
  - H_s has +1 on δ_O,i for i ∈ O and −1 on δ_D,j for j ∈ D
  - R_s = σ_ε² · 100² / n. **σ_ε² is the per-possession points variance in points²**, about 1, and is used in this unit everywhere.
  - Standard update: S = H P Hᵀ + R, K = P Hᵀ / S, δ ← δ + K(z − Hδ), P ← P − K S Kᵀ.
  - P is re-symmetrized after each date. Everything is float64.
  - The two directed observations of a stint are processed in sequence, home offense first.
  - **Amended at #475 (Original, exact).** The block filter absorbs all observations of one game date jointly (`batch = date`). With independent observation noise this gives the sequential posterior and log-likelihood exactly, up to roundoff. The posterior does not depend on the order within a date. The likelihood mask is constant within a date, because regular-season and playoff games never share a date, and the window edges are season boundaries. So the counted log-likelihood does not depend on that order either. Rows keep panel order (game, then stint, home offense first).
  - **Playoff mask (amended at #475).** Every directed observation carries `include_in_loglik`. Playoff stints update the state in date order, as C1's "reads every stint in date order" requires (§3.1). Only regular-season stints inside the MLE window enter the likelihood. Playoff rows never enter the likelihood. Play-in games (game-id prefix `005`) are treated like playoff rows. Canonical sources that carry no play-in identifier have none, and their rows follow the `playoff` flag.
- **Level and home terms.**
  - μ_d is the possession-weighted league level, 100·Σy / Σn, over directed observations in the 30 days before d within season s.
    - Before 30 days of the season have elapsed, the window extends into the last 30 days of the most recent earlier season with canonical rows (**Original**, mirroring M11's `recent:30` level).
  - h is the home coefficient of the long-run target R⁽ˢ⁾ of the season's dated parent: seasons before s, or the 2023 parent for s ≥ 2023. It is fixed per parent (**Original**).
- **Prediction step (drift).** At each game date d, before any update:
  - P_ii += q_s · Δ + Q_s,off · b for every cohort member.
    - Δ is the global number of calendar days since the previous processed game date, the same for all members, so drift is added exactly once per elapsed day.
    - b is the number of season boundaries crossed since the previous processed date. It is 0 within a season, 1 at a normal season start, and 2 at the first processed date after a missing canonical season. The offseason jump applies to cohort members and to re-entering players alike (§3.7). This is **Inferred** from "injury, age, role or coaching"; treating the offseason as a distinct jump is Original.
    - Evicted players accrue drift only at re-entry (§3.7), with the same formula over the whole absence.
  - Drift is an independent random walk per player and side (**Inferred**: "adding some uncertainty before each update").
  - **No variance cap, in any filter (amended at #475, Original).** v1 capped re-entry at σ_0,s² but not in-cohort drift. That caused a variance drop at the 251st canonical game day of absence, and it made `kalman-diag` (uncapped) differ from `current_pulse` in the cap as well as the covariance.
    - The independent #475 review measured a uniform cap on the §3.7 synthetic world with the true θ. The cap would bind for about 90% of player-dates from season 2 on, in both the main world and the NBA-scale world. The cap would then replace the drift model and make the exact MLE misspecified, the same defect that disqualified the diagonal MLE.
    - Every variance growth is therefore uncapped and identical across the dense, block and diagonal filters, for in-cohort drift and for re-entry alike. With no cap, in-cohort drift and re-entry give the same marginal variance, so eviction loses only cross-covariance.
    - Drift across the missing canonical seasons (2011-12, 2013-14 and 2017-18) accrues in full at the next processed date. That is the random-walk model's own prediction.
    - #360 reports the distribution of re-entry variances and the largest P_ii in the production pass.
  - Seasons without canonical rows have no processed dates. Their calendar days and boundaries accrue at the next processed date.
- **Entry and initialization.**
  - A player's first stint enters him with δ = 0, P_ii = σ_0,s² and zero cross-covariance.
  - BIL starts at the 2004-05 opener with every player at entry values. C1's 1995-96 PIPM start is replaced, which is **Original**. 2004-05 is burn-in.
- **As-of output.** The rating for date d uses δ and p after all updates from dates before d and before any update on d.
- **Parameters.** θ = (σ_ε², q_O, q_D, Q_O,off, Q_D,off, σ_0,O², σ_0,D²): seven positive values, fit on the log scale.
  - **Fitting (amended at #475).** Maximize the exact prediction-error log-likelihood Σ_s [−½ log(2π S_s) − ½ (z_s − H_s δ)²/S_s] of the **active-cohort block filter** (§3.7). The terms run over the directed stints with `include_in_loglik`.
  - **MLE window (amended at #475, Original).** The MLE filter starts cold, with every player at entry values, at the 2018-19 opener.
    - 2018-19 is burn-in. It updates the state but adds nothing to the likelihood.
    - The likelihood counts the regular-season stints of 2019-20 through 2022-23, all before 2023-07-01. Directed observations number about 0.25 M (182,901 for 2020-21 to 2022-23, measured by the review).
    - The window has no missing canonical season. Its rolling priors come from walk-forward parents 2018–2022 only, so no `in_sample_parent` prior enters θ.
    - The production pass (§3.7) still starts at the 2004-05 opener. The MLE filter's cold start differs from production's state at 2018-19 only through burn-in.
    - The manifest records `theta_source = "block-mle-2019-2022"`.
  - **Why the diagonal MLE was dropped (#360 gate; ADR-0064).** On the §3.7 synthetic world, the diagonal-filter likelihood preferred its own θ̂ over the truth on all five seeds checked, by 6.6 to 15.1 log-likelihood units. The exact likelihood preferred the truth by 2.6 to 9.1, and criterion 3 failed on 3 of 5 seeds.
    - Under NBA-like starter collinearity, the adversarial review found that the diagonal MLE shrinks every drift parameter 2.5 to 4.7 times. The block filter run with that θ̂ then fails criterion 5 (0.978 < 0.98).
    - The diagonal likelihood is misspecified, so Wilks' theorem does not support its profile intervals.
    - A date-batched block pass over three real seasons takes about 12 s, so the exact MLE is feasible on the pinned window.
  - **Concentrated σ_ε² (exact reparameterization).** All other variances are expressed relative to σ_ε². Scaling P and R together leaves the gains and innovations unchanged, so the filter runs once per θ′ = (q, Q_off, σ_0²)/σ_ε². Then σ̂_ε² = (1/N) Σ v_s²/S̃_s in closed form, where N and the sum run over the `include_in_loglik` rows only, and the reported θ is the rescaled θ′. The six free log-ratios are optimized.
  - **Optimizer (amended at #475).** L-BFGS-B on the six free log parameters, with **central** finite-difference gradients (step 1e-3 in log space), at most 100 iterations, `ftol` 1e-10 on the start-offset objective, and `gtol` 1e-3.
    - The objective is offset by its value at the start. Without the offset, the large constant part of the log-likelihood makes the relative-reduction test stop the fit early (Original, #360).
  - **Multi-start (amended at #475).** Two starts: the starting values below, and those values with every q, Q_off and σ_0² ratio multiplied by 0.25.
    - θ̂ is the start with the higher log-likelihood.
    - The fit is accepted if the two maxima agree within 1.0 log-likelihood unit.
    - Otherwise the worse start is restarted once from θ̂. If the maxima still differ by more than 1.0, #360 stops before the full build and reports. There is no silent choice.
    - **Budget.** The 2k + 1 points of each central-difference gradient may be evaluated in parallel processes. The result is identical to a serial run.
  - **Starting values.**
    - σ_ε² starts at Var(points per possession) over regular-season rows from the MLE period.
    - q_s starts at (1 per 100)² / 365 per day, Q_s,off at (1 per 100)², and σ_0,s² at (2 per 100)².
    - These are Original. They are start points only and are not used in any final estimate.
  - **Data period.** The MLE window plays the role of C1's 2005-06 to 2017-18 period and ends before 2023-07-01, so 2019-23 outputs carry the development-period label. **Original.**
  - θ is fit once and frozen.
    - `drift-season` refits θ with the same block MLE, window and multi-start rule, with q_O = q_D = 0.
    - `kalman-diag` uses the primary θ unchanged, with the same uncapped drift, so it isolates covariance alone.
    - `current-ridge`, `current-lgbm`, `current-ridge-lgbm` and `kalman-off` also keep the primary θ. Their z uses their own priors, but θ is not refit (Original: one θ per filter form).
  - **Double counting (Inferred, disclosed).** δ is a deviation from a prior that is refreshed from the same box games the stints come from. Information can therefore enter o = p + δ twice when p moves. BIL does not correct for this (§5).

### 3.7 Covariance architecture for the 16-GB host (pinned)

**Sizing (measured 2026-12-08 on BIL canonical rows with ten players, all 19 canonical seasons).**

| Quantity | Value |
| --- | --- |
| Players per season | 441 to 606 |
| Distinct players, 2004-05 to 2022-23 / to 2025-26 | 1,950 / 2,259 |
| Possession rows per season | 195,128 to 224,039 (≈ 4.05 M total) |
| Stints per season | 29,768 to 36,245 |
| Stints, 2004-05 to 2022-23 / to 2025-26 | 520,310 / 623,610 (×2 directed observations) |
| Game dates per season | 187 to 212 |

- **Dense full history (not used).** The state has n = 2 × 2,259 = 4,518 dimensions. P takes 4,518² × 8 B = 163 MB, so **memory is feasible**.
  - Each scalar update touches all of P: about 2n² ≈ 41 M flops and roughly 326 MB of memory traffic. On Apple Silicon that is about 3 to 5 ms.
  - 1.25 M directed observations therefore take about 1 to 1.7 hours per pass. One filtering pass is feasible.
  - An MLE is not. L-BFGS-B with 7 parameters and forward differences needs about 8 passes per iteration, which is hundreds of hours.
  - **Measured at review (2026-12-09).** The block filter on real rows (2020-21 to 2022-23, 182,901 directed observations) takes 17.2 s with game batches and 12.1 s with date batches. The largest real cohort over all 19 canonical seasons is 696 players.
  - Every arm rebuild would also cost about 4 to 17 times the block design.
  - This is the issue's falsification condition in its runtime form.
- **Pinned design (Original; amended at #475).** θ comes from the exact block-filter MLE on the pinned window (§3.6). Ratings come from one full-history pass of the same active-cohort block filter with that θ.
  - **Cohort and activity clock.** Activity is measured in **canonical game days**, meaning dates that have canonical stints, so seasons without canonical rows do not evict the whole league. The cohort on date d is the set of players with a stint within the last 250 canonical game days before d, about 1.2 seasons. Dense P is kept over the cohort only: δ and P_cohort.
  - **Eviction.** At the first date of each season and at every 28th game date, any player outside the cohort is evicted. His δ_i and P_ii are stored with his last date, and his cross-covariances are dropped.
  - **Re-entry.** On his next stint he re-enters with the stored δ_i and the variance P_ii + q_s·(calendar days since eviction) + Q_s,off·(season boundaries crossed), with zero cross-covariance. This is uncapped, as is all drift (§3.6, amended at #475).
  - **Size and cost.** The cohort is expected to hold at most about 1.6 × the players per season, so n ≲ 2 × 1,000 = 2,000 and P ≲ 32 MB. The measured maximum is 696 players, so n = 1,392 (see Capacity). #360 rechecks the maximum of its own pass and records it in the freeze. A scalar update costs about 8 M flops, roughly 0.3 to 0.7 ms. A pass over 1.25 M observations takes about 6 to 15 minutes.
  - **Capacity (amended at #475, Original).** The real maximum is 696, so real-data runs preallocate 736 cohort slots (one slot per player, holding his offense and defense states) instead of doubling to 1,024. Doubling would waste about half the matrix-product work. If the cohort outgrows the capacity, the slots grow by 25%. Growth is exact, because a free slot has zero covariance.
  - **Updates.** H has only 10 nonzeros, so P Hᵀ is a 10-column gather and the rank-1 downdate is the only O(n²) step.
- **MLE bounds (amended at #360 review, ADR-0066).** L-BFGS-B runs with log-scale lower bounds: q ≥ 1e-7, Q_off ≥ 1e-5 and σ_0² ≥ 1e-3 (as ratios to σ_ε² in the concentrated fit). These values are numerically indistinguishable from 0 for the likelihood. They stop boundary optima from crawling log θ toward −∞, as in the v2 gate (Q̂_off,O ≈ 1e-6, stress q̂ ≈ 1e-9), and they prevent exp underflow. Original.
- **Runtime guard (preregistered).** #360 times the first 2 seasons of the block pass before the full run and extrapolates. If the projected full pass exceeds 3 hours, `current_pulse` uses the diagonal filter, the manifest records `filter = "diag"`, and `kalman-diag` becomes identical and is dropped. **Original; it must be disclosed.**
  - **Amended at #475.** The MLE does not fall back to the diagonal filter. If a single MLE-window pass takes more than 120 s, #360 stops and reports before fitting.
- **Diagonal filter (`kalman-diag` only).** P is diagonal, and after each update only the diagonal of K S Kᵀ is subtracted. It costs O(10) per update, so a pass runs in seconds. Its drift is uncapped like the other filters. Since #475 it is not used to fit θ.
- **Memory budget.** Peak RSS must stay below 12 GB. The stint panel is about 1.25 M × (10 int32 ids + 6 float64) ≈ 110 MB.
- **Synthetic recovery (must pass in #360 before any full-history fit; upgraded at #475).**
  - **Setup.** 300 players over 6 seasons, 30 teams of 10 each, and random five-player units. 120,000 directed stints with n ~ Poisson(4) + 1. True δ paths are drawn from the drift model with the true θ pinned at:
    - σ_ε² = 1.0
    - q_O = q_D = 0.01 per day
    - Q_O,off = Q_D,off = 1.0
    - σ_0,O² = σ_0,D² = 4.0
  - **Calendar.** 180 game days per season and a 150-day offseason. Each season, 5% of players retire and are replaced by rookies.
    - **Amended at #475.** A third of the retirees return: half after missing one season, half after missing two.
    - A two-season absence spans more than 250 canonical game days, so re-entry with dropped cross-covariance is exercised. In v1 no evicted player ever returned, and criterion 2 was vacuous.
    - True paths are the uncapped random walks of the filter's own drift model, so the exact MLE is correctly specified apart from the cohort approximation.
  - All filters use the uncapped drift (§3.6). The block filter is date-batched. The block filter uses the production window (250 canonical game days) and eviction schedule.
  - **Pass criteria:**
    1. The block filter with no evictions equals the dense filter to an absolute tolerance of 1e-8 on δ and P.
    2. With the 250-game-day cohort, the block filter's filtered δ correlates with the truth at least 0.98 × the dense filter's correlation. **Non-vacuity (amended at #475):** at least one evicted player must re-enter, and the gate reports the count. If none does, the criterion fails.
    3. **Exact block-filter MLE recovery (amended at #475).** The MLE uses the §3.6 procedure: concentrated σ_ε², central differences, two starts. Its likelihood covers every observation after the first season, which is burn-in.
       - σ_ε² must be recovered with |log θ̂ − log θ| ≤ log 1.1. ~~σ_0² with ≤ log 1.5~~
       - **Replaced by ADR-0067 (preregistered, after the ADR-0066 rerun also failed on seed 2023).** For the main world, criterion 3 is a joint likelihood-ratio check on fresh seeds 2025, 2026 and 2027. Each seed needs two-start agreement, the σ_ε² tolerance and criterion 5, and the pooled Σ 2(ℓ̂ − ℓ_true) must be ≤ χ²₂₁,₀.₉₅ = 32.67. The per-parameter rules below applied to seed 2023 and remain reported.
       - **Amended at #360 after the v2 gate run (post hoc, ADR-0066).** σ_0,O² and σ_0,D² are judged by the same 95% profile-likelihood coverage as q and Q_off (below). The ≤ log 1.5 point error is still reported, but it is not binding. This was decided after σ̂_0,O² = 6.97 (truth 4.0) failed the point tolerance on seed 2023.
       - For q, Q_off and (amended, ADR-0066) σ_0², the 95% profile-likelihood interval must cover the truth: LR = 2(ℓ̂ − ℓ_profile(truth)) ≤ 3.84. A profile fixes the absolute parameter at its true value and maximizes over the other six absolute log parameters, σ_ε² included, without concentration. Each profile is the best of two fits, one warm-started from θ̂ and one from the truth.
       - Weak identification of the drift terms is expected and is reported.
    4. Appending later stints leaves every earlier as-of rating unchanged, for the block filter and for the diagonal filter.
    5. The block filter with θ̂ gives filtered δ whose correlation with the truth is at least 0.98 × that of the block filter with the true θ.
  - **NBA-collinearity stress world (added at #475).** The same calendar and returners, with NBA-like drift: σ_ε² = 1.0, q = 0.001 per day, Q_off = 0.25 and σ_0² = 1.5 on both sides.
    - Each team has a fixed starting five. Each slot of a unit holds the slot's starter with probability 0.7, and otherwise a different player from the team's bench. The expected starter overlap is 70%.
    - Criteria 2 and 5 must pass in this world, with θ̂ from its own exact block MLE (two starts). Criterion 3 is reported but not binding, because weak drift identification is expected at this scale.
  - **Failure.** If any binding criterion fails, #360 stops before the real-data fit and reports. There is no silent fallback.
  - **Seeds.** The main world uses seed 2023 and the stress world seed 2024. Both are fixed before the run, with no reruns over seeds. **Amended (ADR-0067, preregistered).** Criterion 3 for the main world is judged on fresh seeds 2025, 2026 and 2027 instead; seed 2023's results stay reported.

### 3.8 Centering and outputs

- Both systems emit o, d and net per player. Season PULSE is per season. Current PULSE is per date, from the opener to the last regular-season date of each season, with the M11 adapter schema (#346) carried forward on dates without games.
- Current PULSE centering: at each d, the possession-weighted means of o and d are set to 0 over players with possessions in the current season before d. The weights are the same box-log possessions as the prior centering (§3.5): the current season before d, or the previous season at the opener.
- There is no replacement level: unrated players get 0 in M11 views, which is the canonical cold value and `game_cold = 0`. This differs from xPM's −2 wrapper. C1 publishes no replacement level (**Original**).
- **`season_pulse_ahead`.** Only players with a season-t Season PULSE are rated on dates in season t+1. Rookies and players absent in season t are unrated (0). Values are the season-t centered ratings.
- **M11 model IDs:** `current_pulse`, `season_pulse_ahead`, and one ID per §7 arm, such as `current_pulse_kalman_diag`. They are scored with `m11_run score --adapter <id> <parquet> <config_hash>`, with no harness edit.

### 3.9 Optional dependencies

**Amended at #359 (2026-12-08, before any fit).**
- `xgboost==3.4.1` requires Python 3.12 or newer, so it carries the marker `python_version >= '3.12'`. On Python 3.11 the primary build therefore fails closed.
- `scikit-learn==1.9.1`, the version `openrapm` already pins, is added because the LightGBM and XGBoost estimator wrappers need it.
- On macOS, LightGBM and XGBoost need the OpenMP runtime (`brew install libomp`).
- CI installs the `pulse` extra.

- **Extra.** #359 adds a new `pulse` extra to `pyproject.toml`: `lightgbm==4.7.0` (already pinned in `openrapm`), `xgboost==3.4.1` and `catboost==1.2.10`. On 2026-12-08, `uv` resolved all three on the local Python 3.14 host. #359 must also confirm Linux wheels for CI's Python 3.12, and `uv.lock` must stay in sync.
- **Fail closed.** The `season_pulse` and `current_pulse` builds **refuse to run** if any of the three is missing. There is no silent reweighting. Arms that need only the ridge (`prior-ridge`, `prior-zero`) run without them.
- **Tests.** Unit tests of the GBDT path use `pytest.importorskip`. CI installs with `pip install ".[dev,pilot,rapm,openrapm]"` on Python 3.12, which provides LightGBM but not XGBoost or CatBoost. #359 either adds `pulse` to the CI install or documents the skips.
- **Typing.** `mypy src` is strict. GBDT libraries are imported through `importlib.import_module`, as in `bil.models.openrapm.development`, never with top-level imports.
- **Install check.** The `uv` resolution done on 2026-12-08 is not an install test. #359 installs the wheels on Python 3.14 macOS arm64 and Python 3.12 Linux, and records the result.
- **Versions.** Recorded in every manifest. A change of library version is a new build.

## 4. BIL inputs, clocks, data periods and feasibility

| Step | BIL input | As-of clock | Fitted parameters and data period |
| --- | --- | --- | --- |
| Stint panel | Canonical model rows (#314 sources) | Rows dated before *d* | — |
| Long-run target R⁽ᵗ⁾ | Regular-season rows, seasons < t | — | Fixed λ (Inferred from C2 and C1). Parents ≤ 2022 walk-forward; 2023 parent for evaluation |
| Box prior models | Box logs (`BOX_PINS`), shot detail, rows | Season t's appearances (Season PULSE) | Cross-fitted fold models per parent; ridge α by inner grouped CV |
| REML penalties | Three earlier seasons' rows and priors | — | Per parent; evaluation uses 2020-23 |
| Rolling prior | Box logs and shot detail in s−2..s before *d* (regular season) | Games before *d* | Parent maps (above) |
| Kalman θ | Directed stints 2018-19 (burn-in) to 2022-23; likelihood on regular-season 2019-20 to 2022-23 | — | Exact block-filter MLE once (#475); development-period label for 2019-23 |
| Kalman state | Directed stints before *d* | Dates before *d* | — (filtering, not fitting) |
| μ_d, h | Rows in the 30 days before *d*; pre-2023 rows | Before *d* | h per parent |
| M11 heads, level | M11 harness | — | 2021-23 development games (M11 freeze) |

**Data-period rule.** Every parameter BIL fits uses only data before 2023-07-01. Evaluation seasons use the 2023 parent, the 2020-23 REML penalty and the frozen θ. The Kalman state and the rolling prior keep reading 2023+ games strictly before each date. That is filtering with frozen parameters, as with DARKO (#310), not fitting.

**Leakage guardrails.** Each must be shown by a test:
- **Append invariance.** Appending later games leaves every earlier as-of value unchanged: rolling prior, μ_d, Kalman state, centering and cohort membership.
- **Cross-fitting.** No player's prior uses a model that trained on any of his rows.
- **Walk-forward.** Parent t never reads a season ≥ t, apart from the three early seasons' documented exception.
- **No realized future minutes.** M11 projected views use #39 projections.

**Feasibility.**
- **Prior fits.** A parent fits 2 sides × 5 folds × 4 models, 40 models in all, on at most about 9,000 rows × about 50 features each. That takes minutes per parent for 19 parents (2004 to 2023), within an overnight budget.
- **Rolling prior.** About 2,982 dates × about 600 players, with weighted sums updated incrementally.
- **Kalman.** See §3.7.
- **Memory.** Every stage stays below 12 GB, runs serially, and puts DuckDB spills in private staging.

## 5. Unknowns register and architectural exit gate

1. **Feature list.** C1 gives categories, C2 gives 15 inputs, and fouls drawn is unavailable. BIL uses §3.3's Original list, and the lineup-regression inputs are omitted.
2. **The four models' hyperparameters and training weights.** Unknown; BIL uses the §3.3 Original values.
3. **Long-run target details.** The penalty, intercepts, minimum exposure and how "every earlier season" is weighted beyond the half-life are Unknown. The earlier write-up (C2) used "nine-year normal RAPM". BIL maps every player-season (i, k) to the player's single long-run R⁽ᵗ⁾_i (§3.2). The alternative reading, mapping each season to a season-centered target, is not run.
4. **Cross-fit grouping rule.** Unknown; BIL hashes player ids into 5 groups.
5. **REML window and fixed effects.** Unknown; BIL uses three earlier seasons with μ and h fixed effects. Whether C2's "score-conserving" constraint survives in C1 is Unknown.
6. **Kalman state form.** Whether the state is a deviation from a moving prior or a level, whether there is mean reversion, whether the observation is per stint or per possession, how μ and home are handled, and whether playoffs are read are all Inferred or Original (§3.6).
7. **Covariance form.** C1 does not say. BIL's active-cohort block is Original (§3.7).
8. **Rolling prior weights and the "prior maps".** Unknown. BIL uses a 365-day half-life, regular season only, and the dated Season PULSE stack. Those models were trained on single-season rows, and applying them to three-season weighted inputs is a train/apply mismatch. BIL keeps it and discloses it.
9. **Initialization and rookies.** C1 uses 1995-96 PIPM plus age; BIL starts cold at 2004-05. C1's draft model is not replicated.
10. **Interim settings.** C1 says its filter settings are "interim until a refit on the cross-fitted prior". Which version is live is Unknown.
11. **Restatement.** Whether historical published ratings were restated by later versions is Unknown. C1 publishes no version history.
12. **Double counting** between the refreshed prior and δ (§3.6) is not corrected.
13. **Variance bound (#475).** C1 does not say whether a returning or long-tracked player's uncertainty is bounded. BIL bounds nothing: drift and re-entry are uncapped in every filter (Original).
14. **Shot-zone source mismatch (#475).** Season PULSE zone shares pool the regular season and playoffs (roles table), while the rolling prior's are regular season only (§3.5). This is kept and disclosed.
15. **Training weights and minimum exposure (#475).** How C1 weights player-seasons that share one long-run target is Unknown. The per-player recency budget and E_i ≥ 1,000 (§3.2) are Original.

**Architectural exit gate.** BIL does not chase undisclosed constants. Each unknown is closed by the stated Original or Inferred rule and, where it could change results, by at most one preregistered alternative (§7). No further forms are added after #361's freeze. No search over features, hyperparameters, windows or θ may be run on 2023+ outcomes or against published PULSE values. #361 delivers M11b when the frozen reference, the registered ablations and the gaps report are published, whatever they show. A later improvement needs a new issue and a new freeze.

## 6. Published PULSE values (ADR-0057)

- **Never used in modelling.** The following are PULSE outputs: published Season PULSE, Current PULSE and playoff ratings, projections, leaderboards, findings and benchmark JSON files, and C1's tables (top players, credit checks, external benchmarks, REML penalty ranges). They never enter fitting, selection, tuning, calibration, centering, feature choice or arm choice.
- **Stated rules and constants are method inputs.** These may be used directly:
  - the 0.4/0.2/0.2/0.2 stack weights;
  - the two-season half-life;
  - five groups;
  - the 3,000, 4,500 and 300 penalties (C2's earlier lineup update and C1's plain-RAPM range, used as plain penalties: Inferred);
  - the three-season rolling window;
  - the "earlier seasons only" REML rule;
  - the MLE-not-forecast-error rule.
- **Post-freeze aggregate diagnostic (optional, permitted).** Only after #361 commits its freeze record, an agent may download CourtSignal's published rating files from the origin site.
  - **Basis.** robots.txt alone (`User-agent: *` / `Allow: /`, read 2026-12-08).
    - Unlike xPM, the site does not say its ratings can be downloaded. They are internal data shards of the web app.
    - No terms-of-use page exists, so the terms are unverified.
    - This departs from ADR-0054's archive-only route.
  - **Capture limits.** One pass only, at most 1 request per second. Only the named season rating shards needed for matching are fetched (the `/data/ratings-*.json` and `/data/current-ranks/season-*.json` patterns, seen in the app's `data` chunk `data-BpQ2eErY.js` on 2026-12-08), and their list is recorded before the fetch.
  - **Storage.** Private, under `data/raw/external/pulse/`, with SHA-256 receipts.
  - **What may be committed.** Only aggregate statistics: correlations, mean differences and RMSE on matched player-seasons or player-dates, with attribution to courtsignal.net.
  - Use stays private and noncommercial. Agreement is not evidence of accuracy (project plan rule 5).

## 7. Preregistered evaluation for #361

**Data periods**
- All selection and fitting happens before 2023-07-01 (§4).
- **Pre-2023 daily diagnostics exclude dates from 2004-05 to 2010-11** (amended at #475). The exclusion has two sources:
  - On dates from 2005-06 to 2007-08, `season_pulse_ahead` holds the in-sample 2004–06 ratings. On dates from 2008-09 to 2010-11 it holds the ratings of rated seasons 2007–2009, whose REML windows contain in-sample-parent priors (#359).
  - On dates from 2004-05 to 2006-07, Current PULSE's rolling prior uses in-sample parents.

  The §3.3 prior-RMSE diagnostics are season-level and use only rated seasons 2008–2022 with walk-forward parents, so this exclusion does not apply to them. No Gold or Silver metric is affected.
- 2023-24 and 2024-25 are `gold`, labelled *previously inspected*. 2025-26 is `silver`, labelled *development-exposed*.
- 2026-27 is not scored until a cohort pin is authorized.

**Freeze first.** Before any 2023+ outcome is scored, commit `docs/research/pulse-freeze-v1.json`, following `xpm-freeze-v1.json`. It holds:
- the `bil.*` import-closure hashes;
- the manifest hashes of every PULSE build and arm;
- parent α values, REML penalties, h per parent, the μ_d rule, rookie means and the fold-hash map;
- θ for each Kalman arm, `theta_source` (`block-mle-2019-2022`), the multi-start log-likelihoods, and the filter used;
- the upgraded synthetic-recovery result (both worlds) and the measured cohort maximum;
- per-arm configuration hashes and `omitted_arms`;
- library versions;
- the M11 harness commit;
- the specification and ADR text hashes.

**Primary arms**
- `current_pulse`: as-of daily.
- `season_pulse_ahead`: season t's Season PULSE held for season t+1.

**Comparators**
- `ei_daily` (BIL's R1 EPM replication; published EPM never enters)
- `darko_dpm` on corrected folds (#310)
- LEBRON v2 `classic_A` (lag 1)
- `pipm_classic`, `bpm_bpm2`, `xpm` (frozen exports, hash-checked)
- `openrapm`, `team_daily` and `hca`

**Possession predictor (fixed now)**
- level + Σ_offense o − Σ_defense d, per 100, from the as-of ratings before the game's date.
- The level is LEBRON v2 `classic`'s `recent:30` head, reused without reselection as in #332, #338 and #355.
- There is no context term. Unrated players get 0.

**Harness views (`src/bil/evaluation/`, M11 protocol)**
- **Native view:** primary for possession MSE.
- **Shared M11 views (secondary):**
  - context-matched and context-free possessions;
  - the actual-minutes game view, both full-roster and established-only;
  - the projected-minutes game view, with canonical exports through `m11_run --adapter`.
- **Diagnostics:** offense-only and defense-only; rookie, low-minute, traded and home/away slices; playoffs separately.
- **Keys and game value.** Scoring uses DARKO's exact keys. The game value for unrated players is 0. There is no native game layer: PULSE publishes no game layer.

**Decision metrics**
- **Overall possession MSE (native view)** decides every ablation.
- **Overall projected-minutes margin MSE (shared view)** decides the external-claim check against DARKO. C1: "Against DARKO's daily ratings … Current PULSE has lower game-margin error."
- **Rule:**
  - An arm improves only if the game-clustered 95% bootstrap interval of the paired difference lies entirely below 0 (2,000 resamples, seed 2023).
  - Each mechanism is its own question, with no multiplicity correction.
  - A mechanism counts as a PULSE gain only if its ablation is worse in Gold, meaning the whole interval is above 0.

**Secondary metrics**
- margin RMSE and win log loss with game- and week-clustered intervals;
- Brier score and calibration;
- year-to-year stability of the last regular-season snapshot (reported per model with player counts);
- prediction of next-season independent RAPM (≥ 250 possessions per role, #28 labels).

**Ablations**
- No ablation reselects anything not listed. "Refit" means the dated parents are refit on the same pre-2023 data.
- **Season PULSE ablations** (scored as `season_pulse_ahead` variants):
  - `prior-ridge`: ridge only, weight 1.
  - `prior-lgbm`: LightGBM only. This is the single-GBDT comparison.
  - `prior-ridge-lgbm`: ridge 0.4 and LightGBM 0.2, renormalized to 2/3 and 1/3. **Amended at #359 (2026-12-08):** registered because the #359 falsification fired. On rated seasons 2008–2022, against R(t+1), the four-model stack's pooled prior RMSE (o 1.107, d 0.927) was worse than this leaner stack's (o 1.100, d 0.925). As #359 prescribes, the four-model stack stays the primary `season_pulse_ahead`. Details are in `docs/research/pulse-season.md`.
  - `prior-nocf`: no cross-fitting. One model per parent is fit on all training rows.
  - `prior-zero`: plain one-season RAPM, λ = 3,000 and 4,500, with zero prior. This mirrors C1's plain-RAPM comparison.
  - Each refits its own REML penalty, except `prior-zero`, whose penalties are fixed.
  - **Not run:** C1's primary Season PULSE checks (same-season game credit, within-game and absence). The M11 harness has no split-half view, so Season PULSE is tested only in season-ahead use.
- **Current PULSE ablations** (scored as daily arms; all except `drift-season` keep the primary θ):
  - `current-ridge`: rolling prior maps from the ridge only.
  - `current-lgbm`: rolling prior maps from LightGBM only.
  - `current-ridge-lgbm`: rolling prior maps from ridge 0.4 and LightGBM 0.2, renormalized. **Registered at #475** to mirror `prior-ridge-lgbm`.
  - `kalman-off`: δ ≡ 0, rolling prior only.
  - `kalman-diag`: diagonal covariance, with the primary θ and the same uncapped drift.
  - `drift-season`: q_O = q_D = 0 with the offseason jump kept, and the other θ refit by the exact block MLE on the §3.6 window (amended at #475). Its ratings come from the block filter, or from the diagonal filter if the runtime guard fired.
- **Structural head-to-heads.** Each is decided on possession MSE (native view) and on projected-minutes margin MSE (shared view):
  - `current_pulse` against `darko_dpm`. The game metric is the external claim. C1's own comparison uses "games 0 to 6 days after each Monday", a different protocol.
  - `current_pulse` against `ei_daily`, `lebron`, `xpm` and `season_pulse_ahead`.
  - `season_pulse_ahead` against `bpm_bpm2` and `pipm_classic`.

**Falsification** (from #357, #359 to #361)
- Report every negative ablation.
- **Four-model stack.** If `prior-ridge`, `prior-lgbm` or `prior-ridge-lgbm` is not worse than `season_pulse_ahead` in Gold, or `current-ridge`, `current-lgbm` or `current-ridge-lgbm` is not worse than `current_pulse` in Gold, the stack is not a demonstrated gain for that estimand. Say so directly.
- **Stint-level Kalman.** If `kalman-off` is not worse than `current_pulse` in Gold, the filter adds nothing over the rolling prior. If `current_pulse` does not beat `darko_dpm` on projected-minutes margin MSE in Gold, record that BIL's replication does not reproduce C1's claim. This is not evidence about PULSE itself.
- **Baselines.** If `current_pulse` does not beat `hca` and `team_daily` on projected-minutes margin MSE, or `hca` on possession MSE, report it.
- **Runtime guard.** If the §3.7 runtime guard fired, report it beside every Kalman result.
- Only mechanisms with reproducible out-of-sample gains go forward to M11 final (#349) and M12.

**Outputs**
- `docs/research/pulse-validation.md` and `pulse-validation-v1.json`.
- The M11 leaderboard artifacts.
- A gaps report listing every Original and Inferred deviation from C1 and C2 (§5).

**Agreement diagnostic.** Only after the freeze (§6).
