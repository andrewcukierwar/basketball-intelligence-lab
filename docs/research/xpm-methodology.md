# xPM: methodology specification and unknowns register (M11a.1, #351)

**Status:** Specification only, nothing implemented yet. It pins the xPM reference estimands, the BIL input mapping and clocks, the unknowns, the architectural exit gate and the #355 evaluation, before any fitting. [ADR-0056](../DECISIONS.md#adr-0056--xpm-architectural-reference-and-use-of-published-xpm-values) records the decisions.

**Labels:**
- **Documented:** stated in X1 or X2.
- **Inferred:** a reading of indirect or ambiguous evidence.
- **Experimental:** a BIL test arm.
- **Original:** a BIL choice where the sources are silent.
- **Unknown:** not published, or held only in runtime values that were not retrieved.

Nothing here may be fit, selected, tuned or calibrated against published xPM ratings, xPM forecasts or game lines (ADR-0056). The project plan's rules 1 and 5 apply to xPM outputs as they do to EPM, LEBRON, PIPM and BPM.

This is an **architectural** replication. xpmhoops.com publishes a five-step design without code or parameter tables. BIL builds each mechanism on its own data, fits every undisclosed parameter on folds before 2023-07-01, and tests the distinctive mechanisms by preregistered ablation (§5, exit gate).

## 1. Sources

| ID | Source | Used for |
| --- | --- | --- |
| X1 | [XPM method page](https://xpmhoops.com/method/), as rendered by the site's JS bundle `https://xpmhoops.com/assets/app.6fc66a52e5.js` (SHA-256 `6fc66a52e59c36e2e1f770c128de8d0a4a44da10cfd0069480a3d7099d4f2d91`). Retrieved 2026-12-07. | The five steps, the in-season refresh, centering, the team-rating and minutes rules, the −2 replacement level, and the stated caveats |
| X2 | [XPM live test, 2026-27 — protocol](https://xpmhoops.com/live/protocol.html) (SHA-256 `16de7693b932530116f429a295ab3af249709ae521638232217f8a1e4e77bd6b`), fixed 2026-11-03, revision 2 of 2026-11-09. Retrieved 2026-12-07. | The back-to-back coefficient, the expected-share rule, and the per-possession margin form |
| S7 | Medvedovsky, [stabilization rates and padding](https://kmedved.com/2020/08/06/nba-stabilization-rates-and-the-padding-approach/), 2020, as recorded in [LEBRON §3.2](lebron-methodology.md) | Padding constants only (§3.2, §3.4) |

**Retrieval (2026-12-07).** The lead made one read of each file. `xpmhoops.com/robots.txt` is `User-agent: * Allow: /`. The sitemap lists no terms-of-use page, and X1 links none. X1's text was extracted from the bundle's `viewMethod` template. Its `${…}` placeholders are runtime values loaded from the site's ratings data, which was deliberately not downloaded. They include the displayed B2B value, the in-season note, the game-odds weights, pace, home edge and spread, and the uncertainty constants λ and s². Each is **Unknown** here unless X2 states it. No xPM rating, forecast or downloadable data file was read.

## 2. Estimands

X1: "XPM rates every NBA player in points per 100 possessions above an average player, on offense and defense. It is built and tuned for one job: predicting the margins of games that haven't been played yet." (**Documented**.)

- `oXPM` and `dXPM` in points per 100 possessions. Positive is good on both sides. `XPM = oXPM + dXPM` (**Inferred** from "on offense and defense" and from X2's single total rating per player).
- **Season-ahead (Documented as a product):** ratings before a season's first game, used for that season's games. X1 reports season-ahead test rows.
- **In-season daily as-of (Documented as a product):** "The ratings refresh every morning from the in-season version of the model." BIL emits a rating for every date *d* from regular-season and playoff games strictly before *d*. Only this estimand enters #355's outcome benchmark, as M11 requires.
- **Primary configuration `xpm`:** 2PA luck weight 0.25, full game-state controls, box and demographic prior, future-margin-tuned stack, in-season refresh on, overlap penalty `overlap-load`, and X2's B2B −1.70 in the forecast layer only (every fit uses the pre-2023 b̂, §3.6). Every alternative is an ablation of `xpm` (§7).

**Out of scope:**
- X1's uncertainty range, trade machine, season and playoff simulator, schedule-strength table, starting-five diagnostics, playoff-minutes re-rating, and career projections.
- X1's game-odds mixture with a team "margin rating" Kalman filter. M11's `team_daily` arm is BIL's team-only comparator. M11's margin heads supply the home edge, spread and win probability.
- ESPN injury-list minutes redistribution for historical games (§3.8; infeasible without historical pregame availability).
- Seasons before 2004–05 for possessions (X1 parses from 2000–01).

## 3. Pipeline specification

X1 lists "Five steps": lineups, luck out, game state in, box score and aging, tuned on the future. It then gives the in-season refresh, the centering rule and the game layer.

### 3.1 Possession and lineup panel

- **Documented (X1):** "7.6 million possession segments with all ten players on the floor, parsed from 2000-01 to 2025-26 play-by-play." About 1% of games cannot be parsed.
- **Inferred:** a "segment" splits a possession at substitutions, so every segment has one ten-player lineup.
- **Original (BIL panel):** BIL's canonical model rows, the ledger LEBRON, PIPM and OpenRAPM use (#314):
  - `gold` 2004–05 to 2024–25 (#171) and `silver` 2025–26 (#166);
  - the registered `conditional_16` cohort before 2023-07-01 (3,368,797 rows, 16 seasons), plus 2023–25 `gold` and 2025–26 `silver`;
  - no canonical rows exist for 2003–04, 2011–12, 2013–14 and 2017–18.
- **Exposure rule (Original, as #314).** One row is one possession with fixed lineups. Rows dropped by the canonical build, mainly possessions with mid-possession substitutions (`multiple_lineups`) and period-end rows, are absent. BIL does not split them into segments; that would need a new possession build, which is out of scope. Each row has unit exposure before decay weighting. Regular-season and playoff rows train the RAPM components (§3.3, **Original**). Play-in rows follow the canonical build.
- **Row content.** The ten player IDs by role, `model_points`, the pre-possession score and clock (`home_score_time` family, #24/#223), `offense_home` with neutral-site coding, the game date and the luck columns (§3.2).

### 3.2 Luck adjustment

**Documented (X1):** "Each made free throw and three, and a quarter of each two, is replaced by the shooter's expected make, so opponents' hot or cold shooting stops being charged to defenders." X1 also says "The luck adjustment strips a little real signal; non-shooting bigs can be off by a few tenths from this channel."

- **Inferred:** every attempt, made or missed, is replaced. Replacing only makes would bias points downward, and "expected make" is a probability over attempts. The 2PA weight is a 25% blend:

  y_xpm = points + Σ_FTA (p̂_FT − made) + 3 · Σ_3PA (p̂_3P − made) + w₂ · 2 · Σ_2PA (p̂_2P − made), with w₂ = 0.25.

- **Ablation switch (#352):** w₂ ∈ {0, 0.25, 0.50}, plus `raw` (y = `model_points`).
- **Shooter p̂ on both sides.** The expected make is the shooter's (**Documented**). **Inferred:** a defense's possessions therefore use the opposing shooters' p̂, with no team-opponent rate, unlike PIPM and LEBRON variant A. This is #314 variant B in its model-row form (`shooter_modelrow_asof`, ADR-0053).
- **Ownership (Original, reusing #314 and #138).** An attempt adjusts the possession whose `model_points` hold its points: makes by `score_allocation`, misses by the unique possession of the shooter's team containing the event. #314's `OWNED_SQL` admits only `fg3` and `ft`. #352 adds `fg2` with the same rules. Ambiguous or uncovered misses are counted and left unadjusted. Technical and flagrant free throws stay outside `model_points` and are not adjusted. V3 team heaves are not field goals and are not adjusted. Offensive rebounds and later points after a miss are not adjusted (**Inferred**, as LEBRON §3.1).
- **Strict as-of p̂ (Original, #314 pattern).** For a possession on date *d*, p̂ is the shooter's model-row makes and attempts this season before *d*, padded with S7's X toward his prior-season rate. The prior-season rate is padded with the same X toward the prior-season league rate, so a shooter without a prior season starts at the league rate. The padding constants are X_FT = 24.11, X_3P = 242.61 (#314) and X_2P = 127.33 (S7's `fg2_pct` row, new here). Prior-season rates come from the pinned box logs (`BOX_PINS`), as in `lebron-luck-v4`. Each possession's target is computed once on its own date and reused by every fit whose window contains it. No later information enters a target.
- **Strict as-of league recentering (Original, amended).** Amended 2026-12-07 before any #355 freeze, after #352's development-season falsification showed −0.5 to −0.8 per 100 drift inherited from #314's padded p̂ (no 2023+ outcome inspected). For each shot class *c* (ft, fg3, fg2) and each possession on date *d*, δ_c(d) is the league's realized make rate minus its mean p̂ over the same attempts, using only regular-season, same-season, model-row owned attempts dated strictly before *d* (the ownership of the p̂ counts). Then p̂′ = clip(p̂ + δ_c(d), 0.001, 0.999). δ_c(d) = 0 when fewer than 500 such league attempts of class *c* precede *d*, including opening day (500 is an Original threshold, not tuned). p̂′ replaces p̂ in every xPM arm (w₂ = 0, 0.25, 0.50). The unrecentered p̂ is kept in the output only for audit, not as an arm. #314 and LEBRON are unchanged. **Amended 2026-12-09 (#427, Original, [ADR-0061](../DECISIONS.md#adr-0061--xpm-v2-amendments-after-v1-scoring-425-426-427)):** this amendment came after `xpm-freeze-v1` had been scored on 2023+ outcomes. It was motivated by a pre-2023 review, chosen on 2004–2022 seasons only, and binds `xpm-freeze-v2`. δ_c(d) is computed over a **trailing window**. It uses the attempts on game dates in the 30 days ending at the last game date strictly before *d*, rather than every earlier attempt of the season. The 500-attempt threshold and the clip are unchanged. The season-to-date residual double counts: each shooter's p̂ already adapts to his own makes, so the residual against it shrinks as attempts accumulate, and the cumulative mean keeps carrying the larger early gaps. A trailing window measures the current gap. The 30-day window is Original and was not tuned. The rule was chosen over a prior-weighted alternative (δ estimated against the prior-season mean and applied with weight x/(a_b + x)) by a criterion declared before either was built: fewer development seasons beyond ±0.2 per 100 at w₂ = 0.25.
- **Code boundary.** #352 builds `src/bil/models/xpm/possessions.py`. It imports `bil.models.lebron.luck` helpers (`pad`, the SQL fragments, `season_sources`) read-only and never edits `src/bil/models/lebron/` (ADR-0056).
- **Conservation check (#352).** The league-mean drift of adjusted minus actual points must stay within 0.2 per 100 per season (#352's falsification).

### 3.3 Game-state time-decayed ridge RAPM

**Documented (X1):** "A time-decayed ridge regression on every possession, with controls for score margin, late-game margin, garbage time and end-of-game fouling."

**Model (Inferred form, Original details).** For cutoff *d*, minimize

Σ_p w_p (y_p − a_{s(p),m(p),r(p)} − C_p g − X_p b)² + λ_O |b_O|² + λ_D |b_D|²

over possessions before *d* aged at most 1,825 days.
- y_p is the luck-adjusted target (§3.2), times 100.
- X_p holds +1 for the five offensive players' offense columns and −1 for the five defensive players' defense columns, so a positive `dXPM` component is points prevented.
- C_p are the controls below. They are unpenalized and fitted jointly with the players.
- w_p = 0.5^(age_p / h) is the decay weight, with age in days before *d*.
- The fit reuses `bil.models.rapm.targets.fit_joint`, the two-penalty joint solver #223 uses. The players are not given a prior: the box prior enters through the stack (§3.6, **Inferred** from #354's component list).

**Controls (pre-possession state only, never the possession's own outcome or the final margin).** Columns from #24's `context_ablation.feature_columns` and #223's `final_context_masks.garbage_time` are reused unchanged. One column is new.

| Control | Definition | Label | Reuse |
| --- | --- | --- | --- |
| Home | `offense_home`: +1 home offense, −1 away, 0 at neutral sites | Original (X1 lists no home control; the context head needs it) | #24, #223 |
| Score margin | `margin_clipped`: offense minus defense before the possession, clipped to ±20 | Documented control, Original form | #24, #223 |
| Game time | `period_2`, `period_3`, `period_4`, `overtime`, `end_of_period` (≤ 24 s left in the period), `final_two_minutes` (period ≥ 4, ≤ 120 s left) | Original | #24, #223 (`home_score_time`) |
| Late-game margin | `margin_clipped_x_late` = `margin_clipped` × [period ≥ 4] | Documented control, Original form | #24 `score_late` |
| Garbage time | `garbage`: period ≥ 4 and the unclipped absolute pre-possession margin ≥ 20 | Documented control, Original threshold | #223 `garbage_time` |
| End-of-game fouling | `foul_state`: period ≥ 4, ≤ 60 s left in the period, and the offense leads by 1 to 10 points before the possession | Documented control, Original definition | New in #352 |

- **Why a state flag for fouling (Original).** Intentional fouls are identified by the trailing defense's behavior during the possession. Flagging the foul event itself would condition on the possession's outcome, which #352 forbids. The flag marks the pre-possession states in which the trailing team typically fouls. The 0–2 s bucket finding in [rapm-context-ablations-2022-23](rapm-context-ablations-2022-23.md) is consistent with large point rates in these states.
- **Per-season-month intercept (Original, amended).** The ridge fit includes one unpenalized intercept per season and calendar month (per side if the fit separates offense and defense). This absorbs month-level drift in the luck-adjusted target (#352: 2021-22 at w25 runs from +1.40 in October to −2.62 per 100 in April, season mean about −0.9). Within-month drift is not absorbed and could load onto players whose minutes cluster in time. #355's `w2-0` ablation, the arm with the least drift, tests whether this matters. Amended 2026-12-07 before any #355 freeze; no 2023+ outcome inspected.
- **Intercept notation and forecast rule (Original, #353).** a_{s,m,r} is the intercept of the cell (season s, calendar month m, regular or playoff r). The fit does not separate sides, so there is one intercept per cell, not one per side. Playoff rows train the fit (§3.1) and have their own month cells. In the solver the chronologically last cell is the reference and the others are unpenalized dummy columns. Scoring a possession whose cell has no fitted intercept (a cutoff inside a month with no earlier rows) uses the latest fitted regular cell at or before it in the same season, else the previous season's last fitted regular cell. A playoff possession uses the latest fitted playoff cell of its season, else its season's last fitted regular cell. The rule was fixed before any outcome was scored.
- **Controls, not weights (Inferred).** X1 says "controls," so each enters as a covariate in the joint fit. No row is dropped or down-weighted in the primary.
- **Baseline context (ablation `ctx-base`).** #223's `home_score_time` family only: no late margin, garbage or foul columns.
- **Sub-form alternatives (Original, at most one per unknown):**
  - `gt-weight`: garbage rows down-weighted to 0.5 in place of the `garbage` column (#24's `W_half` rule).
  - `foul-wide`: `foul_state` over ≤ 120 s and offense leads by 1 to 12.
- **Hyperparameters (Original).** Half-life h ∈ {90, 180, 365, 730} days (#26's `H*` temporal set in `bil.models.rapm.multiseason`, maximum age 1,825 days) and λ_O, λ_D ∈ {1,000, 2,000, 4,000, 8,000, 16,000, 32,000} (#26's `PENALTY_GRID`).
  - They are chosen once, for `xpm`, on #26's development blocks: the four regular-season blocks of each of 2021–22 and 2022–23, so eight fit origins.
  - The search is #26's one-pass coordinate search, not a full grid. For each h, a shared λ is chosen on the grid. Then λ_D is varied over λ* × {1/4, 1/2, 2, 4} with λ_O held, and then λ_O with λ_D held. This needs at most 4 × (6 + 4 + 4) = 56 configurations × 8 origins = 448 fits, plus #26's edge extensions.
  - The criterion is pooled possession MSE against unadjusted actual points over the eight blocks, predicted as intercept + context + lineup sum from the fit at each block's cutoff.
  - Every ablation reuses the selected values. Nothing is re-tuned per arm (#24's rule).
  - Selected λ and h are labeled a development-period selection, as LEBRON's α.
- **Code boundary.** #223's `final_context.fit_context_arm` is specific to its W2 window and 2023-10-01 opening offset, and `multiseason` refuses 2025–26. xPM therefore calls `fit_joint` and #24's `feature_columns` directly, with its own loader over #314's season sources. `final_context_masks.garbage_time` takes a `SeasonLoad`, which `multiseason` cannot build for 2025–26. #352 therefore restates its rule on xPM's own arrays: period ≥ 4 and |`home_before` − `away_before`| ≥ 20. A parity test checks the restated rule against `garbage_time` on a 2018–22 `SeasonLoad`. No `bil.models.rapm` module is edited.

### 3.4 Box-score and demographic prior and aging

**Documented (X1):** "Twenty box-score rates plus age, height, draft slot and experience set each player's starting estimate and aging path." X1 also says XPM "is also harder on players past 34, which game results support." X2 cites a no-data estimate "for a 22-year-old 35th pick," so the prior has a branch that needs no box data (**Documented**).

**The twenty rates (Original; X1 does not list them).** Thirteen are `bil.features.box` `box-v1` features, unchanged. Seven are new, computed in `src/bil/models/xpm/features.py` from the same `Appearance` fields with `bil.features.box.Feature`. `box.py` and `FEATURE_VERSION` are not edited.

| # | Code | Definition | Source | Padding |
| --- | --- | --- | --- | --- |
| 1 | `fg2_pct` | (fgm − fg3m) / (fga − fg3a) | box-v1 | S7 X = 127.33 attempts |
| 2 | `fg3_pct` | fg3m / fg3a | box-v1 | S7 242.61 attempts |
| 3 | `ft_pct` | ftm / fta | box-v1 | S7 24.11 attempts |
| 4 | `fg3_share` | fg3a / fga | box-v1 | Rebuilt from padded fg2a and fg3a |
| 5 | `fga_per_36` | fga per 36 min | box-v1 | S7 89.62 poss |
| 6 | `fta_per_36` | fta per 36 | box-v1 | S7 197.58 poss |
| 7 | `ast_per_36` | ast per 36 | box-v1 | S7 55.57 poss |
| 8 | `tov_per_36` | tov per 36 | box-v1 | S7 425.69 poss |
| 9 | `oreb_per_36` | oreb per 36 | box-v1 | S7 `trb` 60.52 poss |
| 10 | `dreb_per_36` | dreb per 36 | box-v1 | S7 `trb` 60.52 poss |
| 11 | `stl_per_36` | stl per 36 | box-v1 | S7 632.61 poss |
| 12 | `blk_per_36` | blk per 36 | box-v1 | S7 151.22 poss |
| 13 | `pf_per_36` | pf per 36 | box-v1 | S7 218.92 poss |
| 14 | `pts_per_36` | pts per 36 | new | Rebuilt: 2·fg2a·fg2% + 3·fg3a·fg3% + fta·ft% (LEBRON rule) |
| 15 | `fg3a_per_36` | fg3a per 36 | new | S7 29.29 poss |
| 16 | `usage_per_36` | (fga + 0.44·fta + tov) per 36 | new | Rebuilt from padded parts |
| 17 | `ts_pct` | pts / (2 · (fga + 0.44·fta)) | new | Rebuilt from padded parts |
| 18 | `fta_rate` | fta / fga | new | Rebuilt from padded parts |
| 19 | `mpg` | minutes per game played | new | 5 games at the league rotation mean (Original) |
| 20 | `gs_share` | games started / games played, from the pilot's opening lineups (LEBRON box prior's rule). Seasons without pilot lineups (2003–04, 2011–12, 2013–14, 2017–18) use the [PIPM spec's](pipm-methodology.md#4-bil-inputs-clocks-and-leakage) proxy: the share of the player's games in which his minutes ranked in his team's top five | new | 10 games at the league share of appearances that are starts (Original) |

- **Padding (Original).** Each rate is padded toward the league mean on the same clock: (count + X·μ) / (denominator + X), as in the LEBRON box prior. S7's possession X is converted to minutes as X · 48 / (league possessions per 48), computed on the same clock. A player with no minutes in the window gets every rate at μ.
- **Demographics (Documented inputs, Original form).** From #307's `RookieAttributes`, read only where `known_as_of ≤ d`:
  - age at *d*, standardized as in `RookieAttributes.design`, plus its square and a hinge (age − 34)₊ (Original, from X1's "past 34" note);
  - height, standardized as in `design`;
  - log1p(pick) / 4 and an undrafted flag, as in `design`;
  - experience = log1p(min(15, seasons since the first NBA season)). The first season is the earliest of the first box-log appearance (2003–04 onward) and the bios' `earlier_bio_season`. Otherwise it is the draft year + 1 (Original);
  - an attribute-missing flag. Missing attributes are imputed with the training mean of first-season players (Original).
  - **Draft source and experience fallback (Original, #353, #413).** The season-level bios file is not used. Draft slot comes from the pinned SportsDataverse draft history (`bil.data.draft_history`, `build_crosswalk_from_draft_history`, 1996 to 2025 drafts), joined by NBA player ID. A record is read only when its `known_as_of` (`draft_known_as_of`) is on or before the player's debut date. Pre-1996 veterans stay "missing" and are never labeled undrafted. The first season is the earliest of the first box-log season and the season implied by the dated rosters' `exp` field (roster season minus `exp`, 0 for `R`), read only from roster files of the debut season or earlier. Height and birth date are static attributes from those rosters and the #217 ledger.
  - **Season-ahead rows are dated.** A player's season-ahead `P` is dated `max(opener, known_as_of)`, so a rookie's row is dated at his debut. #354's season-ahead consumer must read only rows with `as_of_day ≤ d` (`features.prior_as_of`), and `prior_ahead.parquet` carries an `after_opener` flag.
  - #307's crosswalk was built for 2018–25 careers. #353 extends it to every 2003–26 player with the same bios pin and rules, and reports coverage by season.
- **Two dated ridge mappings per side (Original).** Each uses inputs = the 20 standardized padded rates + demographics + a no-minutes flag. Targets are #28's `issue-28-v1` independent RAPM labels, keyed by (origin, target season, player). Fits are weighted by label possessions, with players having ≥ 250 possessions per side (#30, LEBRON).
  - `prior-ahead`: inputs from season *s*−1 (demographics at the target date), target season *s*. This is the season-ahead starting estimate P. Its age terms carry the aging path.
  - `box-now`: inputs and target from the same season. It maps the rolling 90-day rates to B90 (§3.5).
  - α ∈ {0.1, 1, 10, 100, 1,000}, chosen on the DARKO M9.4 development folds scoring 2021–22 and 2022–23, as the LEBRON box prior did. This is labeled a development-period selection.
- **Dated parents.** As the [LEBRON box prior's table](lebron-box-prior.md#box-mappings): output season *s* uses the fit at the latest extended-reference origin closing *s*−1 or earlier. Output seasons from 2023–24 use `extended@2023-06-13`, which uses data before 2023-07-01 only. 2004–05 and 2005–06 have no dated parent; they are burn-in seasons with no xPM output (§4).
- **Ablation `prior-box`.** Demographics and experience removed from both mappings. A player with no box data then sits at the mapping's intercept. It refits both mappings' dated parents with the selected α, which is not reselected.

### 3.5 In-season components

**Documented (X1):** "The ratings refresh every morning from the in-season version of the model, fit the same way on weekly refreshes of every season from 2005-06." The detail note is a runtime value (**Unknown**).

The 90-day box and 60-day plus-minus windows come from #350 and #353, not from X1. They are labeled **Original (issue-specified)**.

- **B90:** the 20 rates over the player's regular-season games in [max(*d* − 90 days, season opener), *d*), padded as in §3.4 and mapped through the dated `box-now` parent. Demographics at *d*.
- **M60:** a zero-prior ridge RAPM (§3.3's controls, selected λ, uniform weights) on luck-adjusted regular-season possessions in [max(*d* − 60 days, season opener), *d*).
- **R:** §3.3's multi-year decayed RAPM at *d*.
- **P:** the `prior-ahead` estimate, with demographics at *d*.
- **Windows stay inside the current season (Original).** Before a team's first game, B90 is μ-padded and M60 is 0, so the stack falls back on P and R. A player returning from injury keeps his older games in R and P. Only the windows thin out.
- **Cadence (Original, from X1's weekly training refreshes and the 16 GB budget).** Tuning seasons use weekly cutoffs: the season's opening day and every 7th day after it through the last regular-season date. R is refit weekly, and a daily snapshot uses the latest weekly R fitted before *d*. P, B90 and M60 are recomputed daily for the evaluation seasons. Every input precedes *d* either way.

### 3.6 Stack and future-margin tuning

**Documented (X1):** "Every weight is fit to predict the next season's game margins from earlier seasons only, with players weighted by expected rather than actual minutes." X2's rule uses Npos, the mean of the two teams' possessions in the game, and per-possession ratings.

**Form (Inferred from #354's component list, Original details).** Per side *k*:
- season-ahead: xPM_k = a_P,k P_k + a_R,k R_k, with R through the end of *s*−1;
- in-season at *d*: xPM_k = c_P,k P_k + c_R,k R_k + c_B,k B90_k + c_M,k M60_k.

There is no intercept, because §3.7 sets the level.

**Tuning target.** For each regular-season game *g*, from the team box logs (available for every season, including those without canonical rows):

margin_g = Npos_g/100 · [ h + b · (B2B_home − B2B_away) + Σ_{c,k} w_{c,k} · ΔS_{c,k,g} ] + ε

- ΔS_{c,k,g} = Σ_home (m_i/48) C_{i,k} − Σ_away (m_i/48) C_{i,k}.
- m_i is the expected minutes (below). h is 0 at neutral sites.
- h, b and the weights are fitted jointly by least squares on the same pre-2023 games (b is free in sign; NNLS applies to the weights only). This b is b̂, the `b2b-refit` value (§3.8). Each stack parent has its own b̂: season-ahead ratings use the season-ahead parent's and in-season ratings the in-season parent's. X2's −1.70 never enters any fit; it enters only the forecast layer of the arms that use it.
- Npos is the game's actual mean possessions (**Inferred**: X2's scoring rule, applied here to the training games only), from canonical rows. Target seasons without canonical rows (2011–12, 2013–14, 2017–18) use the mean of the two teams' box-log `poss` for the game (Original). **Amended by #354 (Original):** every season uses the box-log mean, because canonical rows are only 0.85 to 0.86 of box possessions and would put canonical and box-only seasons on different scales ([xpm-stack.md](xpm-stack.md)); `stack_run --npos canonical` keeps the literal reading. Pregame forecasts use #39's frozen pace instead (§3.8).

**Expected minutes (Original reuse, leak-free).** `bil.models.team_outcomes.project_minutes` (#39): the mean of each player's minutes over the team's last 10 earlier games, falling back to the previous season at the opener, with players whose last earlier team differs pruned, rescaled to 240. It is the projection #240 and M11's projected-minutes view use. Realized minutes never enter tuning.
- X2's live-test rule uses the mean possession share over a player's previous 10 games, summed over the players who appeared. It is **Documented** for the live test only. BIL does not use same-day appearances.
- #170's availability-adjusted minutes need pregame injury reports, which exist only for the 2026–27 live cohort, so they are not used.

**Samples.**
- Season-ahead: every regular-season game of target season *s*, rated with components frozen before its first game. Target seasons 2006–07 to 2022–23, including 2011–12, 2013–14 and 2017–18, whose margins and minutes come from box logs.
- In-season: every regular-season game in [cutoff, cutoff + 7 days) for each weekly cutoff, rated at that cutoff. Target seasons 2006–07 to 2022–23 with canonical rows. 2011–12, 2013–14 and 2017–18 have none and are excluded.
- Every target game ends before 2023-07-01.

**Fit (Original).** Nonnegative least squares on the weights, with h and b free and equal game weights. Each side's weights are separate, so O and D are identified by their separate regressors.

**Dated parents.** Output season *s* uses the stack fit on target seasons 2006–07 to *s*−1. Seasons from 2023–24 use the fit on target seasons through 2022–23. A parent needs at least 3 target seasons, so outputs start in 2009–10. 2004–05 to 2008–09 are burn-in seasons that feed later fits but have no xPM output.

**Comparator `stack-poss` (Experimental, #354).** The same components, refit by NNLS on pre-2023 possession outcomes instead of game margins. Unadjusted points per 100 = level + Σ_offense Σ_c w_{c,O} C_O − Σ_defense Σ_c w_{c,D} C_D. The in-season rows are possessions in the week after each cutoff; the season-ahead rows are the following season. The parents are dated in the same way. It retunes the stack weights and then γ (and γ′). It keeps λ, h, α and the RAPM, prior, B90 and M60 components of `xpm`. Its game-layer home edge and b̂ come from a least-squares fit of the pre-2023 game margins on the `stack-poss` team signal.

**Stability (#354's falsification).** #354 reports each weight across the dated parents. If any in-season weight changes by more than 50% of its 2022–23-parent value across the last five parents, or flips between zero and nonzero more than once, the stack is unstable. The preregistered remedy is a ridge penalty toward the 2022–23-parent weights, with its strength chosen by chronological inner folds on 2016–17 to 2022–23 (forward-chaining, one target season per fold). This is applied to both objectives alike and recorded before the #355 freeze. No other remedy is permitted. The ridge strength is chosen on folds that include 2021–23, so it carries the development-period label. **Amended 2026-12-09 (#426, Original, [ADR-0061](../DECISIONS.md#adr-0061--xpm-v2-amendments-after-v1-scoring-425-426-427)):** this amendment came after `xpm-freeze-v1` had been scored on 2023+ outcomes. It was motivated only by a review of pre-2023 code, no 2023+ outcome was read to make it, and it binds `xpm-freeze-v2`. The anchor is lagged. The parent dated *t* is shrunk toward the unregularized parent dated *t*−1, so no inner fold and no pre-2023 parent is shrunk toward weights that saw its own test season. The 2022–23 parent is shrunk toward the 2021–22 parent. The strength grid, the folds and the stability rule are unchanged.

**Amended again 2026-12-09 (#462, Original, [ADR-0063](../DECISIONS.md#adr-0063--xpm-stability-ridge-recursive-anchor-responsiveness-bound-and-fallback-462)).** This amendment came after `xpm-freeze-v1` and `xpm-freeze-v2` had both been scored on 2023+ outcomes. It was motivated by a review of pre-2023 artifacts (`xpm-stack-v4.json`): at the κ the folds picked, the lagged ridge made the 2022–23 parent a copy of the unregularized 2021–22 parent (for `xpm`, ‖ridge₂₀₂₂ − plain₂₀₂₁‖ = 0.0017, against 0.124 from plain₂₀₂₂). No arm passed the stability rule after the ridge, and the ridge turned the stable `w2-0` family unstable. No 2023+ outcome was read for it. It binds the next xPM freeze version and leaves `xpm-freeze-v2` as recorded.
- **Recursive causal anchor.** The parent dated *t* is shrunk toward the *regularized* parent dated *t*−1. The first parent is unregularized. Each inner fold and each anchor uses only seasons ≤ *t*−1.
- **Admissible strengths.** A strength on the unchanged grid is admissible only if (a) its parents pass the stability rule, and (b) its 2022–23 parent covers at least half the distance from its anchor to the unregularized 2022–23 parent. The measure is responsiveness, 1 − ‖ridge₂₀₂₂ − plain₂₀₂₂‖ / ‖ridge₂₀₂₁ − plain₂₀₂₂‖. Condition (b) stops a ridge from silently discarding the newest training season.
- **Selection.** The inner folds pick the admissible strength with the lowest MSE.
- **Stable families.** A family whose unregularized parents already pass the stability rule is never regularized, even when the primary stack is flagged.
- **Fallback.** If no strength is admissible, the unregularized parents are kept and the family is reported as unstable. The remedy has then failed, and the falsification stands.

### 3.7 Zero-centering

**Documented (X1):** "Game forecasts depend only on differences between the two teams' players, so the overall level is a convention: each season's ratings are centered so the possession-weighted average player is 0 on offense and on defense."

- **As-of rule (Original).** At each cutoff, oXPM and dXPM are shifted separately so that the mean over players, weighted by this season's possessions before *d*, is 0. On a season's opening day, the weights are the players' previous-season possessions, or equal weights for that day's universe if none played (the LEBRON box prior rule).
- XPM = oXPM + dXPM after centering. #354 tests both invariants to 1e-9.

### 3.8 Team-game forecast layer

**Documented (X1):** "Each player's XPM times his projected minutes for the rest of the season, divided by 48 and summed, with a small penalty for lineups whose players overlap in what they do and a back-to-back term."

**Team rating for game *g* (points per 100):**

T_t = Σ_i XPM_i · m_i/48 − Pen_t + b · B2B_t

Here m_i is the #39 projected minutes for the game, which play the role of X1's projected minutes. Players without a rating get the replacement level (below).

**Overlap penalty, primary `overlap-load` (Original; the form is not published).**
- For four role dimensions k ∈ {usage, assists, offensive rebounds, defensive rebounds}, the team's minute-weighted load is ρ_k = Σ_i (m_i/240) r_{i,k} / μ_k.
- r_{i,k} is the player's rate per 100 on-court possessions (usage = fga + 0.44·fta + tov), from his box-log `poss`, padded with §3.4's S7 constants in possessions. It uses his B90 window, or his season *s*−1 games before he has played this season. Per-100 rates remove pace differences between teams. μ_k is the league's minute-weighted mean on the same clock. **Amended 2026-12-09 (#426, Original, after v1 scoring, [ADR-0061](../DECISIONS.md#adr-0061--xpm-v2-amendments-after-v1-scoring-425-426-427)):** the minutes that weight μ_k, and the standardization of §3.8's role vectors, follow the league reference of the padding. They are current-window minutes when the window holds at least 5,000 player-possessions, otherwise previous-season minutes. A player without window minutes therefore keeps his previous-season rates but gets no weight in a live window.
- Pen_t = γ · Σ_k max(0, ρ_k − 1), with γ ≥ 0. It penalizes rosters whose combined demand for the ball, assists or rebounds exceeds a league-typical team, and never rewards a shortfall.
- γ is fitted by constrained least squares on the in-season stack's pre-2023 game residuals, with the stack weights, h and b̂ held at their dated parents, on target games from 2009–10 to 2022–23. Those games include 2021–23, so γ carries the development-period label.

**Alternative `overlap-cos` (Experimental).**
- Pen_t = γ′ · max(0, S_t − S̄), where S_t = Σ_{i<j} (m_i m_j / 240²) · cos(z_i, z_j).
- z is the player's standardized 20-rate vector, and S̄ is the league as-of mean of S.
- γ′ ≥ 0 is fitted the same way.

**Off switch.** `overlap-off` sets Pen = 0.

**Back-to-back (Documented, X2).** "B2B = 1 when the team played on the previous calendar day; b = −0.0170 points per possession (−1.70 per 100), fit on XPM's 2016-17 to 2025-26 forecast residuals." X1's displayed value is a runtime placeholder.
- **Where −1.70 enters.** Only in this forecast layer, for the primary `xpm` arm and every arm that inherits its layer. It enters no fit. The stack, h, γ, γ′ and the native game-view margin head all use b̂, fitted jointly on pre-2023 games (§3.6, §7).
- **Data-period caveat.** The constant was fit on seasons that overlap BIL's 2023–26 evaluation seasons. Arms whose forecast layer uses it carry the label "external constant fit on overlapping evaluation seasons," which is stricter than PIPM's or BPM's constants, which predate 2023.
- **`b2b-refit` (Experimental).** The forecast-layer b is b̂. The arm differs from `xpm` only in that one number and retunes nothing.
- **`b2b-off`.** The forecast-layer b is 0. It retunes nothing.
- **B2B source (Original).** The team box logs, counting any NBA game (regular season, play-in or playoffs) on the previous calendar day.

**Replacement level.** **Documented (X1):** the end-of-bench players who absorb a listed-out player's remaining minutes are rated "at replacement level (−2 per 100)." **Original:** BIL extends −2 to any projected minutes held by a player without an xPM row, which is wider than X1's use. It is also xPM's game replacement value in the M11 game views.

**Minutes redistribution for listed-out players (Documented, not built).**
- X1's rule: teammates absorb an out player's minutes in proportion to their own, gaining at most 6 and never exceeding 38, with the rest going to replacement-level players.
- It needs a pregame injury list. BIL has no historical one (#170 covers the 2026–27 live cohort only), so no #355 view can use it. It is recorded, and #354 does not implement it.

**Pregame margin.** The predicted home margin is (pace/100) · (T_home − T_away), plus the home edge, mapped through the M11 margin head (§7). X2's h = 0.0197 is not used: it was averaged over 2021–22 to 2025–26.

### 3.9 Degenerate cases (Original)

- **No possessions before *d* for a player:** R and M60 are 0 (ridge toward zero) and B90 is μ-padded, so xPM is driven by P.
- **No `RookieAttributes` and no box history:** P is the `prior-ahead` mapping at league-mean rates, the imputed attributes and the missing flag. X2's −3.82 fill is an xPM output and is never used.
- **A team's first game:** the #39 projection falls back to the previous season's last 10 games. A team with no history gets an empty rotation, as in M11.
- **Traded players:** one rating per player (all components are player-level). Projected minutes follow #39's last-team pruning.

## 4. BIL inputs, clocks, data periods and feasibility

| Step | BIL input | As-of clock (date *d*) | Fitted parameters and data period |
| --- | --- | --- | --- |
| Possessions, lineups, context | Canonical model rows (#314 sources) | Rows dated before *d* | — |
| Luck p̂ | #314 attempts + `fg2`; box logs for prior seasons | Shooter's model-row counts before each possession's date | None: S7 constants, external |
| Decayed RAPM R, context slopes | §3.3 | Weekly fit at the latest cutoff ≤ *d* | λ, h: dev folds scoring 2021–23. Slopes and players: rows before the cutoff |
| `prior-ahead`, `box-now` | Box logs, opening lineups, #307 attributes, #28 labels | Inputs before *d*; attributes with `known_as_of` ≤ *d* | Dated parents (§3.4); evaluation seasons use `extended@2023-06-13` |
| B90, M60 | §3.5 | Current-season games before *d* | Mapping from the dated parent; M60 uses the selected λ |
| Stack weights, h, b̂ | Box-log margins, #39 minutes | — | Dated parents (§3.6); target games end before 2023-07-01. Includes 2021–23: development-period label |
| γ, γ′, stability ridge | Stack residuals; inner folds | — | Games before 2023-07-01. Includes 2021–23: development-period label |
| xPM native game-view head | xPM team signal | — | 2021–23 development games: development-period label |
| b = −1.70 | X2 | — | External, fit on 2016–26 (overlaps evaluation). Forecast layer only; enters no fit |
| M11 margin heads, pace, context head | M11 harness | — | 2021–23 development games (M11 freeze) |

**Data-period rule.** Every parameter BIL fits uses only data before 2023-07-01, through dated parents as in PIPM (`pipm-refit`) and the LEBRON box prior. Development-season outputs that use in-sample parents carry that label. The only post-2023 information in any arm is X2's −1.70, and only in the forecast layer of the arms that use it. No fitted parameter depends on it, and `b2b-refit` and `b2b-off` replace just that one number.

**Leakage guardrails.**
- Every as-of value for date *d* uses only games dated before *d*. A test must show that appending later games leaves earlier as-of values, luck targets, windows and centering unchanged.
- Within a game, context uses only events sequenced before the possession's first event (#24's timing audits).
- Tuning uses projected minutes, never realized minutes. A test injects a realized-minutes change and checks that the tuned weights are unchanged.

**Feasibility.**
- **Memory (16 GB host).** About 4.0 million canonical rows, of which a 1,825-day window holds about 1.1 million. The ridge system has about 1,500 players per side; a dense 3,000 × 3,000 normal matrix is about 72 MB. Peak RSS must stay below 12 GB. Stages run serially, and DuckDB spills go to the private build staging directory.
- **Compute.** About 25 weekly cutoffs × 14 in-season tuning seasons ≈ 350 R fits per RAPM-changing arm, plus about 75 weekly fits for 2023–26, warm-started from the previous week. Five arms change R (`xpm`, `w2-0`, `w2-50`, `raw`, `ctx-base`). `gt-weight` and `foul-wide` use frozen-stack substitution and need only evaluation-season fits (§7). #353 records runtime. If one arm's R build exceeds 12 hours, the ablation arms (never `xpm`) may thin tuning cutoffs to every 14 days. That fallback is preregistered here and must be disclosed.
- **Missing seasons.** 2003–04, 2011–12, 2013–14 and 2017–18 have no canonical rows. They contribute box-log inputs, margins and minutes, but no possession components. R windows that span them simply contain fewer rows. The in-season tuning sample excludes them (§3.6).

## 5. Unknowns register and architectural exit gate

1. **The twenty box rates.** X1 does not list them. BIL uses the Original set in §3.4. Not ablated beyond `prior-box`.
2. **Decay half-life and ridge penalties.** Unknown. Selected once on pre-2023 development folds (§3.3).
3. **Exact game-state definitions.** Margin clipping, the late-game form, the garbage-time threshold and the fouling definition are Unknown. They are defined in §3.3, with `gt-weight` and `foul-wide` as one alternative each and `ctx-base` as the #355 ablation.
4. **Segment construction.** Whether X1's segments split possessions at substitutions (Inferred), and how unparsed games and dropped rows are handled. BIL keeps canonical rows.
5. **How the prior enters.** Whether the box prior is a ridge prior, a stack input or both. BIL stacks it (Inferred).
6. **Stack form and morning-refresh blend weights.** Unknown: the component list, whether weights depend on exposure, and X1's runtime in-season note. BIL uses scalar per-side weights (§3.6).
7. **Whether "every weight" covers the half-life, λ and box coefficients.** BIL tunes only the stack, γ and the home edge on future margins (§3.6).
8. **Window definitions for the in-season refresh.** X1 gives none. The 90- and 60-day windows come from #350.
9. **Overlap penalty functional form and size.** Unknown ("small"). `overlap-load` primary, `overlap-cos` alternative, `overlap-off` (§3.8).
10. **Expected-minutes construction for tuning.** X1 says "expected"; X2 gives the live-test share rule. BIL uses #39 (§3.6).
11. **Runtime values** not retrieved: the game-odds mixture weights, pace, home edge, spread, uncertainty λ and s², the in-season note.
12. **Whether xPM's historical ratings were restated** by later model versions. X1 says its test seasons "were scored several times while the model was built."
13. **xPM's own selection seasons (Documented, X1):** "the 2013-14 to 2016-17 seasons used to choose settings," with test seasons 2017–18 to 2025–26. Which settings were chosen there is Unknown. BIL's selections use its own pre-2023 folds (§4), not xPM's split.

**Architectural exit gate.** BIL does not chase undisclosed constants. Each unknown above is closed by the stated Original or Inferred rule and, where it could change results, by one preregistered alternative. No further forms are added after #355's freeze. In particular, no search over penalty forms, thresholds or window lengths may be run on 2023+ outcomes, and none may be run to match published xPM values. #355 delivers M11a when the frozen reference, the registered ablations and the gaps report are published, whatever their outcome. A later improvement needs a new issue and a new freeze.

## 6. Published xPM values (ADR-0056)

- Published xPM ratings, forecasts, game odds, frozen layers (including X2's −3.82 fill and `frozen_layers.json`), live-test snapshots and the DraftKings lines on the track record are xPM outputs or market data. They never enter fitting, selection, tuning, calibration, centering, the overlap or B2B choice, or arm choice.
- X1's and X2's stated rules and constants are documented method inputs, not outputs: the 100/100/25% luck weights, the B2B coefficient −1.70 (with its data-period label), the −2 replacement level, and the 6- and 38-minute caps. They may be used directly. X1's forecast-error tables are not targets.
- **Post-freeze aggregate diagnostic (permitted, optional).** Only after #355 commits its freeze record, an agent may download X1's published rating files from the origin site.
  - This is a deliberate departure from ADR-0054's archive-only route for PIPM. It rests on robots.txt (`User-agent: *` / `Allow: /`, read 2026-12-07) and X1's statement "Every rating and forecast can be downloaded."
  - Files are stored privately under `data/raw/external/xpm/` with SHA-256 receipts. Use stays private and noncommercial.
  - Only aggregate statistics are committed (correlations, mean differences and RMSE on matched player-dates), with attribution to xpmhoops.com.
  - The site's terms of use are unverified: none was found.
  - Agreement is not evidence of accuracy (project plan rule 5).

## 7. Preregistered evaluation for #355

- **Data periods:**
  - Every selection and fit is made before 2023-07-01 (§4).
  - 2023–24 and 2024–25 `gold`: labeled previously inspected.
  - 2025–26 `silver`: labeled development-exposed.
  - Arms using b = −1.70 carry the overlapping-external-constant label.
  - The 2026–27 preliminary table and future untouched seasons are not scored until a cohort pin is authorized.
- **Freeze first.** Before any 2023+ outcome is scored, commit `docs/research/xpm-freeze-v1.json`, following `pipm-freeze-v1.json` (and `bpm-freeze-v1.json` once #338 commits it). It holds:
  - the manifest hashes of every xPM build and arm;
  - the selected λ_O, λ_D, h and α;
  - every arm's dated stack weights, h, b̂, γ, γ′ and any stability-ridge strength;
  - the configuration hash of each arm;
  - the M11 harness commit.
- **Primary arm:** as-of daily `xpm` (§2).
- **Comparators:**
  - `ei_daily`, BIL's R1 EPM replication. Published EPM never enters.
  - `darko_dpm` on corrected folds (#310).
  - LEBRON v2 `classic_A` (lag 1, as M11).
  - `pipm-classic` (#332).
  - `bpm2` (#338).
  - OpenRAPM v3 `openrapm`.
  - `team_daily` and `hca`.
- **Possession predictor (fixed now).** Each scored possession is predicted as level + Σ_offense oXPM − Σ_defense dXPM, per 100, from the as-of ratings before the game's date.
  - The level is LEBRON v2 `classic`'s `recent:30` head, reused without reselection as in #332 and #338.
  - There is no context term. Players with no rating get 0 (centered average).
  - Every arm uses this predictor.
- **Harness views (`src/bil/evaluation/`, M11 protocol).**
  - Native view: primary for possession MSE.
  - Shared M11 views, secondary: context-matched and context-free possessions; actual-minutes game view, full-roster and established-only; projected-minutes game view. Canonical exports are passed through `m11_run --adapter xpm …` with xPM's game replacement value −2.
  - Offense-only and defense-only diagnostics; rookie, low-minute, traded and home/away slices; playoffs, separately, with held regular-season checkpoints.
  - Scored on DARKO's exact possession and game keys. The freeze record names the harness commit.
- **xPM native game view (Original).** Only xPM's game layer carries overlap and B2B, so the shared game views (player ratings only) cannot test them.
  - The signal is (pace/100) · (T_home − T_away) with §3.8's T, #39 projected minutes and frozen #39 pace.
  - It is mapped through an OLS margin head and Gaussian scale fit per arm on the 2021–23 development games, by the M11 game-head rule. The head is fit on the signal computed with b̂, the pre-2023 B2B value (§3.6), never with −1.70. At scoring, T uses the arm's forecast-layer b: −1.70 for `xpm`, b̂ for `b2b-refit`, 0 for `b2b-off`.
  - The head carries the development-period label, because its games are 2021–23.
  - It is scored on M11's projected-view game keys.
- **Decision metrics.**
  - **Overall possession MSE** (native view; unadjusted actual points). This decides luck, game state, prior and in-season refresh. Days 0–14 and after day 14 are reported but do not decide.
  - **Overall projected-minutes margin MSE** (xPM native game view). This decides the stack objective, overlap and B2B, which act only at game level, and for the external-claim check.
  - **Rule:** an arm or ablation improves only if the game-clustered 95% bootstrap interval of the paired difference (2,000 resamples, seed 2023) lies entirely below 0. Each mechanism is its own question; there is no multiplicity correction (as #332, #338 and X2).
- **Secondary metrics:**
  - margin RMSE and win log loss with game- and week-clustered intervals;
  - Brier score and calibration;
  - year-to-year stability of the last regular-season snapshot;
  - prediction of next-season independent RAPM (≥ 250 possessions per role, #28 labels).
- **Ablations, each against `xpm`.** No ablation reselects λ, h or α: those stay at the values selected for `xpm`. "Refit" below means the dated parents are refit on the same pre-2023 data.
  - **2PA luck:** `w2-0` (FT and 3PA only), `w2-50`, `raw`. These rebuild the luck targets and refit R and M60, then the stack weights, h and b̂ (§3.6), then γ.
  - **Game state:** `ctx-base` (#223's context). It refits R and M60 with the baseline controls, then the stack weights, h and b̂, then γ.
  - **Sub-form sensitivity:** `gt-weight` and `foul-wide`. They refit R and M60 for the evaluation seasons only and substitute them into `xpm`'s frozen stack weights, h, b̂ and γ, with nothing retuned. They are reported as sensitivities and never replace the primary.
  - **Prior:** `prior-box` (demographic, draft, height and experience off). It refits the `prior-ahead` and `box-now` parents at the selected α, then the stack weights, h and b̂, then γ.
  - **Stack objective:** `stack-poss`. It refits the stack weights, the game-layer home edge and b̂, then γ (§3.6).
  - **In-season refresh:** `static`, the season-ahead stack held all season (no B90 or M60, no weekly R update). It uses `xpm`'s season-ahead weights and refits only γ on its own residuals.
  - **Game modifiers:** `overlap-off` (γ = 0), `overlap-cos` (fits only γ′), `b2b-refit` and `b2b-off` (change only the forecast-layer b). Nothing else is refit.
  - **Structural head-to-heads:** `xpm` vs `ei_daily` and vs `darko_dpm` on projected-minutes margin MSE. X1 claims its game forecasts "beat DARKO's in every setup and edged EPM's by an amount within the noise." `xpm` vs `lebron` on possession MSE.
- **Falsification:**
  - Report every negative ablation.
  - **Distinctive mechanisms.** The 25% 2PA weight, the full game-state controls, future-margin tuning and the overlap penalty each count as an xPM gain only if they improve their decision metric in Gold. If one does not, report it directly. `xpm` keeps the documented or registered design regardless (project plan rule 3).
  - **Baselines.** If `xpm` does not beat `hca` and `team_daily` on projected-minutes margin MSE, or does not beat `hca` on possession MSE, report that directly.
  - **Luck drift.** If the league-mean luck drift exceeds 0.2 per 100 in any 2023–26 season, report it (#352).
  - **Stack instability.** If the §3.6 stability rule triggered before the freeze, report both the unregularized and regularized weights.
  - **External claim.** If `xpm` does not beat `darko_dpm` on projected-minutes margin MSE in Gold, record that BIL's replication does not reproduce X1's claim. This is not evidence about xPM itself.
  - Only mechanisms with reproducible out-of-sample gains go forward to M11 final (#349) and M12.
- **Outputs.** `docs/research/xpm-validation.md`, `xpm-validation-v1.json`, the M11 leaderboard artifacts, and a gaps report listing every Original and Inferred deviation from X1 and X2 (§5).
- **Agreement diagnostic.** Only after the freeze (§6).

### 7.1 Implementation decisions made at the #355 freeze (Original)

Recorded before the freeze commit, with no 2023+ outcome inspected. They fill gaps in §7 and add no new arm.

- **`gt-weight` and `foul-wide` are not run (v1; v2 runs them, §7.2).** Both need fresh R and M60 fits substituted into `xpm`'s frozen stack, #353 built neither arm (about 25 minutes of ridge fits per arm on the full schedule, plus rolling M60 fits), and the #354 driver has no fixed-weight substitution mode. The freeze record lists them under `omitted_arms`. §5 closes the unknowns they probe by the primary definitions, so the omission leaves two registered sensitivities unreported.
- **Shared game views and the −2 replacement.** The M11 canonical loader gives every non-LEBRON model a game value of 0 for unrated minutes. `bil.models.xpm.validation` wraps `m11_inputs.canonical_parquet` so `xpm*` snapshots carry `game_cold = -2` and leaves every other model untouched. The harness is not edited. The BPM and PIPM comparators keep 0, as in their own validations. The native possession view uses 0 for unrated players (§7).
- **Native game heads.** One OLS margin head and Gaussian scale per scored layer, fit on the 2021–22 and 2022–23 regular-season games on the same layer computed with b̂: the overlap-load layer for every arm, `overlap-off` and `b2b-refit`/`b2b-off`; the overlap-cos layer for `overlap-cos`. The scored signal swaps in the arm's forecast-layer b (−1.70, b̂ or 0) and its γ or γ′. The raw input is the signal plus `home_edge_points`. The layers are rebuilt from the forecast table's columns and checked against its own signal columns.
- **Comparators in the native game view** go through `game_raw` (projected view) and per-comparator daily heads on the same development games, exactly as `m11_run.run` builds them, so the paired differences use the shared game keys. The decision statistic is the paired margin-MSE difference with a game-clustered 2,000-resample interval, seed 2023. The week-clustered interval and the RMSE and log-loss deltas are reported too.
- **`xpm` vs the structural comparators on possessions** use native heads for `lebron`, `lebron_native`, `openrapm`, `bpm_bpm2` and `pipm_classic` (no context term). `darko_dpm` and `ei_daily` native heads include a fitted context term, so only their shared-view pairs carry a verdict. `hca` and `team_daily` possession comparisons come from the shared views.
- **Variants share `xpm`'s ratings.** `overlap-off`, `overlap-cos`, `b2b-refit` and `b2b-off` change only the forecast layer, so they have no separate possession result.
- **Luck drift** is `mean(y_w − y_raw)` per 100 over regular-season rows of `xpm-possessions-v2`, by season, for 2023–24 to 2025–26, computed after the freeze.

### 7.2 Implementation decisions made at the v2 freeze (#428, Original)

Recorded before the `xpm-freeze-v2` commit. No v2 2023+ outcome had been scored. v1's 2023+ results had been seen, so every v2 comparison carries [ADR-0061](../DECISIONS.md#adr-0061--xpm-v2-amendments-after-v1-scoring-425-426-427)'s labels: Gold is previously inspected and Silver is development-exposed. §7 and §7.1 apply unchanged except as follows.

- **Inputs.** `xpm-possessions-v3` (#427), `xpm-rapm-v3` (re-selected on the v3 targets with the same development procedure; it again selects h = 730, λ_O = 2,000, λ_D = 1,000), `xpm-prior-v4` (#425), `xpm-rolling-v4` and `xpm-stack-v4` (#426 rules). Luck drift is measured on `xpm-possessions-v3`.
- **`gt-weight` and `foul-wide` are run as fixed-weight substitutions** (`stack_run --substitutions`). Each arm's own decayed R and M60 are fit in `xpm-rapm-v3` and `xpm-rolling-v4` with `xpm`'s selected h and λ. They replace `xpm`'s R and M60 inside `xpm`'s dated stack weights, h, b̂, γ and γ′, and nothing is refit. R and M60 are fit for every season, not only the evaluation seasons, so their native game heads are fit on each arm's own 2021–23 signal. They enter the possession and game ablations against `xpm`. `omitted_arms` is empty.
- **B2B-matched diagnostic.** The comparators' game signals have no back-to-back term. Three sets of pairs are reported in the native game view, and none of them decides anything:
  - `xpm-b2b-off` against each game comparator;
  - each comparator with `xpm`'s pre-2023 b̂ term (pace/100 · b̂ · (B2B_home − B2B_away)) added to its raw signal and its head refit on the 2021–23 development games (`<comparator>+b2b`), against `xpm`;
  - the same comparators against `xpm-b2b-refit`, which is the cleanest match, because both sides carry the same b̂ term.

  `xpm-b2b-off` keeps the head fit with b̂, so it is only approximately matched.

  **Amended 2026-12-09 (#464, Original, for the next freeze version; `xpm-freeze-v2` stays as scored).** A single head slope on raw + B2B multiplies B2B by each model's rating-scale slope. On the 2021–23 development games that slope runs from 0.53 (`pipm_classic`) to 1.10 (`xpm`), so the v2 sets were not matched. From now on:
  - `<comparator>+b2b` predicts a + b·raw + B, with a and b fit by OLS of (margin − B) on raw over the 2021–23 development games.
  - The third set replaces `xpm-b2b-refit` with `xpm-b2b-matched`: `xpm`'s overlap-load layer with b = 0, under the same offset head.
  - B therefore enters both sides of the `xpm_b2b_matched_vs_<comparator>+b2b` pairs with coefficient 1. The retained `xpm_vs_<comparator>+b2b` pairs keep the primary `xpm` (−1.70 scaled by its head slope) and are not matched.
- **Universe.** The #425 rolling universe keeps players with box minutes in the previous 1,825 days, so snapshots carry about 46% more rows than v1's. The stack centering is possession-weighted, and the native views use only on-court or projected players, so the decision metrics are unaffected. M11's shared views subtract the unweighted snapshot mean (ADR-0058), so shared-view levels move with these rows. There, `context_calibrated` is the comparable view.
- **Provenance.** `xpm-rapm-v3` and `xpm-prior-v4` were built at branch commits that reached `main` by squash merge (`97fa6e2` and `7e8ca61`). Their manifests' module hashes equal the frozen code.
