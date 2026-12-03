# LEBRON: methodology specification and unknowns register (M10.1, #313)

**Status:** Specification only, nothing implemented yet. It pins the reference estimand, the two published versions BIL replicates, the BIL input mapping and the #318 evaluation. [ADR-0052](../DECISIONS.md#adr-0052--lebron-reference-versions-and-use-of-published-lebron-values) records the decisions.

**Labels:**
- **Documented:** stated by the LEBRON authors, or in a source they cite as the method.
- **Inferred:** a reading of indirect evidence.
- **Experimental:** a BIL test arm.
- **Original:** a BIL choice where the sources are silent.
- **Unknown:** not published.

Nothing here may be fit, selected or tuned against published LEBRON values. The project plan's rules 1 and 5 apply to LEBRON as they do to EPM.

## 1. Sources

All sources were retrieved on 2026-12-03 unless noted.

| ID | Source | Notes |
| --- | --- | --- |
| S1 | BBall Index, [LEBRON Introduction](https://www.bball-index.com/nba/about/lebron), last updated 2022-05-24. First published around 2020-12. | The maintainer read it in a browser and supplied the text and screenshots, because agent fetches get only a client-rendered shell. Includes the FAQ. |
| S2 | BBall Index, [Offensive Roles](https://www.bball-index.com/nba/about/offensive-roles), last updated 2022-08-19 | Maintainer-supplied text, as with S1. |
| S3 | BBall Index, [WNBA LEBRON](https://www.bball-index.com/wnba/about/lebron), with an update dated 2026-06-30 | Maintainer screenshots. Covers decay RAPM, soft archetypes, the box-prior change and Expected LEBRON. |
| S4 | BBall Index NBA home page (screenshot, 2026-12-03) | Shows current role labels: position class, offensive role and defensive role. |
| S5 | Goldstein, [Introducing Player Impact Plus-Minus](https://fansided.com/2018/01/11/nylon-calculus-introducing-player-impact-plus-minus/), 2018-01-11 | Text, plus equation images read from the full-size originals. SHA-256: box table `474c4902…`, combination table `b394b291…`, Wins Added `f0f77cf3…`. |
| S6 | Goldstein, [Defining and calculating luck-adjusted ratings](https://fansided.com/2018/01/08/nylon-calculus-calculating-luck-adjusted-ratings/), 2018-01-08 | Text, with a worked example: 2016–17 Kawhi Leonard. S1 credits the method to Nathan Walker and Goldstein. |
| S7 | Medvedovsky, [NBA stabilization rates and the padding approach](https://kmedved.com/2020/08/06/nba-stabilization-rates-and-the-padding-approach/), 2020-08-06 | Text, plus the padding table image (SHA-256 `d19f7a77…`). |
| S8 | Ryan Davis, [`rapm/rapm.py`](https://github.com/rd11490/NBA_Tutorials/blob/008286411d222a9c516dde4d776f9be593530e1b/rapm/rapm.py), commit `0082864` (2022-09-09) | S1: "We utilized Ryan Davis' tutorial script for our RAPM calculations." |

**Not readable:** the BBall Index pages `/lebron-box-prior/` and terms and conditions, both client-rendered. The Thinking Basketball podcast (#74) has not been listened to. Search snippets from the first research pass (see #46) are used only where marked.

## 2. Versions

BIL replicates two versions. They share one pipeline and differ in four switches. Both are reference configurations; neither is an innovation arm.

| Switch | `lebron-classic`: NBA writeups S1/S2, 2020–22 | `lebron-2026`: S3 changes applied to the NBA |
| --- | --- | --- |
| Plus-minus window | Single-season RAPM (**Inferred**: published per season, and S1 describes no pooling) | 10-year pooled RAPM with exponential decay (**Documented** for the WNBA, S3). The half-life is **Unknown**. |
| Box prior | boxPIPM coefficients (**Documented**, S1+S5) | Separate offense and defense models fit directly on side-relevant features (**Documented**, S3). The coefficients and features are **Unknown**, so BIL refits them (**Inferred**). |
| Roles | 12 hard roles from thresholds (**Documented**, S2) | k-means centroids with fixed-centroid soft GMM membership (**Documented**, S3) |
| Role inputs | Synergy play types, drives per 75, 3PA rate, initiation and isolation rates (**Documented**, S2) | Play-type profiles (**Documented**, S3) |

**Why both.** `lebron-classic` is the only version documented for the NBA. S3 describes its tweaks as adapting the method "for use in the WNBA (and other leagues)" because of smaller samples. Whether the NBA product uses decay RAPM is **Unknown**. The 2026 box-prior and role changes are dated changelog items, so their NBA adoption is **Inferred**. Building both costs only these switches, and they double as #318 ablations.

Expected LEBRON is out of scope. It is a separate predictive product (S3), built from a particle filter on per-100 rates plus decay RAPM, "optimized for predictive accuracy." So are the age-curve forecasting tools S1 mentions. Either can be proposed after #318.

## 3. Pipeline specification

### 3.1 Luck adjustment

- **Documented (S1, S6):** On/off data is luck-adjusted following Walker and Goldstein. S1's example: "my teammates shooting better on free throws when I'm in the game … has nothing to do with me." The unpublished variant without luck adjustment is called BRONNY (S1).
- **Documented (S6), season level:**
  - Offense, free throws: replace on-court teammate FT% with the teammates' season FT%.
  - Offense, threes: regress on-court teammate 3P% to the attempt-weighted pool of on-court and off-court teammate attempts.
  - Defense: replace opponent 3P% and FT% with the team's season opponent averages.
  - Adjusted points = actual + ΔFTM + 3·Δ3PM. Only free throws and threes are adjusted. Two-point shots and offensive rebounds after misses are not.
- **Inferred, BIL possession-level adaptation:** RAPM needs one target per row, so each attempt's made value is replaced by its expected value:
  - adjusted points = points + Σ_FT (p̂_FT − made) + 3·Σ_3PA (p̂_3P − made).
  - Variant **A** (`season-shooter`) uses the shooter's season FT% and 3P%. This is the player-level analogue of S6's season-average replacement.
  - Variant **B** (`padded-shooter`) uses the shooter's padded rate from S7: FT padding 24.11 FTA, 3P padding 242.61 3PA, toward league or archetype means. The only support is an APBR search snippet, so B is **Inferred**.
  - Variant **C** (`none`) is BRONNY.
  - Exactly what changed in the "tweaked" luck adjustment is **Unknown**.
- **Clocks:** S6 uses season-long averages, which is within-season look-ahead and acceptable for the descriptive reference. The forecasting variant must compute p̂ only from games before the possession's game date (**Original**).

### 3.2 Box prior

- **Documented (S1):** "weighted using boxPIPM's weightings stabilized using Offensive Archetypes."
- **Documented (S5): boxPIPM coefficients.** Inputs are pace-adjusted per-36 stats. The prior was fit by weighted regression to Engelmann's 15-year RAPM.

| Input | OPI Box | DPI Box |
| --- | ---: | ---: |
| GS%^2 | 0.632 | 1.924 |
| PTS/36 | 1.144 | 0.049 |
| TRB/36 | 0.143 | 0.259 |
| AST/36 | 0.705 | 0.192 |
| STL/36 | 0.597 | 1.694 |
| BLK/36 | −0.013 | 1.393 |
| TOV/36 | −1.695 | −0.874 |
| PF/36 | −0.059 | 0.251 |
| FTA/36 | −0.308 | 0.055 |
| 2PA/36 | −0.910 | −0.191 |
| 3PA/36 | −0.612 | −0.138 |
| Intercept | −5.621 | −3.521 |

  - GS% is read as games started divided by games played (**Inferred**).
  - The PIPM team adjustment applies only before 2000–01 (S5), so it does not apply to BIL seasons.
  - Whether the DPI Box was fit directly or as Total − Offense is **Unknown**. S3 calls "offense + total, defense as residual" the "historical practice."
- **Stabilization (Documented, S1 + S7):** pad each input as (stat + X·μ) / (denominator + X). S7 gives the values below, fit by differential evolution on every player-game since 2001 to predict rest-of-season performance.
  - The values most relevant to boxPIPM inputs:

    | Stat | X | Denominator |
    | --- | ---: | --- |
    | fg3a_100 | 29.29 | poss |
    | ast_100 | 55.57 | poss |
    | trb_100 | 60.52 | poss |
    | fg2a_100 | 68.39 | poss |
    | blk_100 | 151.22 | poss |
    | fta_100 | 197.58 | poss |
    | pf_100 | 218.92 | poss |
    | tov_100 | 425.69 | poss |
    | stl_100 | 632.61 | poss |
    | fg2_pct | 127.33 | fg2a |
    | fg3_pct | 242.61 | fg3a |
    | ft_pct | 24.11 | fta |

  - The full 26-row table lives in S7.
  - **Documented (S1, S3):** LEBRON replaces the league mean μ with the archetype mean, e.g. "a Post Scorer's 3-point shooting % is regressed toward average 3P% of Post Scorers."
  - **Unknown:** whether LEBRON re-estimated X per archetype (a search snippet says padding values were "calculated for each Offensive Archetype"), and how the "previous year" data in S1 enters.
  - S7 has no points rate, so BIL pads the components and rebuilds points as 2·FG2A·FG2% + 3·FG3A·FG3% + FTA·FT% (**Inferred**).
  - Variants:
    - (i) S7's X with archetype μ is the primary.
    - (ii) X re-estimated per archetype by S7's rest-of-season method on BIL data before 2023-07-01 (**Experimental**).
    - (iii) Global μ (**Experimental**).
    - (iv) Unpadded (**Experimental**).
- **`lebron-2026` box prior:** separate offense and defense regressions on side-relevant padded features, refit on BIL's independent multi-season RAPM targets (#28/#30) using pre-2023 data only (**Inferred**). S3 reports WNBA holdout correlations of about 0.75 (offense) and 0.57 (defense). Only those relative magnitudes are a sanity check; they are not targets.

### 3.3 Offensive roles

- **Documented (S2), classic:** 12 roles, assigned with thresholds hand-designed by the authors.
  - Guard/wing roles: Primary Ball Handler, Secondary Ball Handler, Shot Creator, Slasher, Athletic Finisher, Off-Screen Shooter, Movement Shooter, Stationary Shooter.
  - Big roles: Versatile Big, Post Scorer, Stretch Big, Roll & Cut Big.
  - Inputs: Synergy play types, NBA drive tracking (so roles exist only from 2013), 3PA rate and an estimated initiation rate.
  - Role transitions were reported for players with 100+ scoring possessions.
  - How seasons before 2013 were handled is **Unknown**. LEBRON's database starts in 2009.
- **Documented (S3), 2026:** k-means on play-type profiles defines centroids, and a fixed-centroid GMM gives soft membership probabilities.
  - S4 shows current NBA labels for position class (On/Off-Ball Guard, Wing, Big) and defensive role (Anchor Big, Helper, Point of Attack, Mobile Big, Low Activity).
  - Whether defensive roles enter LEBRON is **Unknown**.
- **BIL proxy (Original/Experimental):** Synergy play types and drive tracking are unavailable, so #315 builds roles from play-by-play and shot detail:
  - shot zone and distance mix
  - assisted share
  - shot action types: driving, pull-up, step-back, cutting, putback, hook/post, alley-oop
  - 3PA rate, AST%, USG%, OREB% and FT rate
- **Soft membership in padding (Inferred):** μ_soft = Σ_k p_k·μ_k.

### 3.4 Prior-informed RAPM

- **Documented (S8):**
  - Rows: stints with possessions > 0.
  - Target: 100·points/possessions, weighted by possessions.
  - Design: one regression with +1 offense columns and −1 defense columns for each player, plus an intercept.
  - Fit: `RidgeCV`, 5-fold, λ ∈ {0.01, 0.05, 0.1}, α = λ·n/2.
- **Documented (S1, S3):** shrinkage goes toward the box prior: "instead of being regularized toward zero … regressed toward the boxscore estimate."
- **Inferred:** fit ridge on y − X·β_prior and add β_prior back. This is the standard equivalence.
- **Original:** BIL uses its canonical possession rows, luck-adjusted per §3.1, with possession weights. λ is chosen by grouped CV on development data only, starting from S8's grid. Home court and other covariates follow S8, which uses none beyond the intercept.
- **Windows:** classic is single-season. 2026 pools 10 seasons with exponential decay; the half-life is chosen on pre-2023 held-out possessions (**Experimental** grid).
- **Combination:** LEBRON does not use PIPM's second-stage combination regression. S1 contrasts LEBRON's "actual RAPM calculations" with PIPM's "estimated RAPM." S5's combination weights (O: 0.247 On/Off, 0.479 Box, 0.205 AVG; D: 0.428, 0.503, 0.296) are recorded for provenance only.

### 3.5 Scale, centering, Wins Added

- **Documented (S1):** LEBRON = O-LEBRON + D-LEBRON per 100 possessions. 0 is average and −2.7 is replacement level. LEBRON measures impact, not talent.
- **Original:** centering on a possession-weighted league mean of 0 per season, because S1 does not give the method.
- **Documented (S1, S5) Wins Added:**

  WA = [ (r̄ + L/2)^13.98 / ((r̄ + L/2)^13.98 + (r̄ − L/2)^13.98) − 0.426 ] × MP/48,

  where L = LEBRON. Reading r̄ as the mean of the player's on-court ORTG and DRTG is **Inferred**. #317 treats Wins Added as optional.

## 4. BIL inputs, clocks and leakage

| Step | BIL input | Clock |
| --- | --- | --- |
| Luck adjustment | Pilot event rows: shooter, 3PA and FTA outcomes, possession ownership (#138) | Season-long for the descriptive build; strict as-of for forecasting |
| Box inputs, GS%, minutes, possessions | Canonical box features (`bil.features.box*`) and starts | As-of the cutoff |
| boxPIPM coefficients, S7 padding values | External constants published in 2018 and 2020 | Their fit data predates the 2023–26 evaluation seasons. No BIL outcome influences them. |
| Roles | #315 proxy | Season-long for descriptive; prior games only for forecasting |
| `lebron-2026` box weights | #28/#30 RAPM targets, fit before 2023-07-01 | Dated parents for each origin, using #305's corrected-fold rules |
| RAPM rows | `gold` 2004–25 (#171) and `silver` 2025–26 (#166) | Possessions before the cutoff |

The descriptive reference uses within-season information by construction. Only the strict as-of variants enter the #318 forecasting benchmark.

## 5. Unknowns register

1. The exact "tweaked" luck adjustment.
2. Whether LEBRON re-estimates padding X per archetype, and how "previous year" data enters the padding.
3. Whether the DPI Box was fit directly or as a residual.
4. The 2026 box-prior features and coefficients.
5. The NBA decay-RAPM half-life and whether the NBA product uses decay RAPM at all.
6. The role thresholds and centroids, and the pre-2013 role handling.
7. Whether defensive roles enter LEBRON.
8. The centering method.
9. The λ actually chosen.
10. The restatement policy: whether published history was recomputed under the 2026 method.
11. The BBall Index terms text.

## 6. Published LEBRON values (ADR-0052)

- **Who captures them:** the maintainer authorized storing published LEBRON values for comparison (2026-12-03). BBall Index serves its ratings through `/api/`, which its robots.txt disallows, so agents must not fetch them. Capture is a manual export by the maintainer.
- **Terms:** the terms page is unreadable to agents. The maintainer confirms the terms permit private noncommercial storage before the first capture.
- **Storage:** files go under `data/raw/external/bball-index/<retrieval-date>/`, which is gitignored, with a SHA-256 receipt and the retrieval date. Each capture is a dated snapshot, because history may be restated.
- **Use:** an agreement diagnostic only, after the #318 configuration freeze is recorded. The values never enter training, padding, λ or half-life choice, role assignment, calibration, or the choice between `lebron-classic` and `lebron-2026`. The repository holds only aggregate agreement statistics, attributed to BBall Index. Agreement is not evidence of accuracy (project plan rule 5).

## 7. Preregistered evaluation for #318

- **Data periods:**
  - Development and every selection (λ, half-life, padding re-estimation, `lebron-2026` box weights, role-proxy method): before 2023-07-01, on #305's corrected folds.
  - 2023–24 and 2024–25 `gold`: labeled previously inspected.
  - 2025–26 `silver`: labeled development-exposed.
- **Primary arms:** `lebron-classic` and `lebron-2026`, both strict as-of daily, each with luck variant A and padding variant (i).
- **Comparators:** frozen `ei_daily`, DARKO DPM on corrected folds, `team_daily` and `hca`. All use matched #39 calibration, with minutes and pace held fixed.
- **Metrics:**
  - Possession MSE, margin RMSE, win log loss and calibration, with game- and week-clustered 95% intervals.
  - Year-to-year stability.
  - Prediction of next-season independent RAPM.
- **Ablations:**
  - Luck adjustment: A, B and C.
  - Padding: (i)–(iv).
  - Roles: hard vs soft.
  - Prior: box prior vs zero (plain RAPM).
  - Window: single-season vs decay.
  - Box prior alone.
  - Clocks: descriptive vs as-of (stability only).
- **Falsification:**
  - Report every negative ablation.
  - If luck adjustment or role padding does not improve out-of-sample prediction, say so. The reference keeps the documented method regardless.
  - If the full model cannot be distinguished from the box prior alone, report that against S1's claim that the prior alone does worse.
- **Agreement diagnostic:** against published values, after the freeze only (§6).
