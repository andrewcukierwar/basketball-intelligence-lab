# ARC and LOKI Methodology Specification (M11c.1)

- **Tracking issue:** [#362](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/362)
- **Specification issue:** [#363](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/363)
- **Downstream issues:** [#364](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/364) (`action_ev.py`), [#365](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/365) (`arc.py`), [#366](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/366) (`loki.py`), [#367](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/367) (M11 validation)
- **Decision record:** `ADR-0060` in [docs/DECISIONS.md](../DECISIONS.md)
- **Status:** Preregistered specification (pre-implementation, zero rating labels inspected)
- **Audit date:** 2026-12-08

---

## 1. Source Audit and Evidence Classification

### 1.1 Published Paper Check (2026-12-08)

On 2026-12-08, BIL audited `lumahoops.org` to check whether LUMA Basketball Research had published full technical papers for **ARC v3** or **LOKI** since 2026-12-03. Both `lumahoops.org/arc/about` and `lumahoops.org/loki/about` still display **`One-pager · Full paper coming soon`**, and `lumahoops.org/changelog` states: *"Open data: published outputs only, CC BY 4.0; the model and its method are not open source. Credit: LUMA Basketball Research."* The current shipped versions are **ARC v3.1** and **LOKI v3.3** (with ARC v4.0 noted as entering development on 2026-12-08).

Each public methodology page below was fetched once on 2026-12-08 (`robots.txt` is `User-agent: * / Allow: /` for public pages) and staged privately outside git in `/tmp/luma-sources/`. **No published ARC or LOKI rating tables, board endpoints, or API outputs were read or downloaded.**

| ID | URL | Retrieved | Bytes | SHA-256 | Role |
| --- | --- | --- | ---: | --- | --- |
| L0 | `https://lumahoops.org/robots.txt` | 2026-12-08 | 169 | `f554f46a26569a9f059794ea21337cd64140d6da1f021ba87e7af671748766cd` | Access policy |
| L1 | `https://lumahoops.org/arc/about` | 2026-12-08 | 270,671 | `9ea6832eaddba6b8a66aad665e13d746c55f89900a31b4abf7be8a7fc824b44c` | ARC v3 one-pager |
| L2 | `https://lumahoops.org/loki/about` | 2026-12-08 | 201,955 | `dece9a4ffcd2724d197f9521642ebee66f750758e6ed45895a5d55010bdcee37` | LOKI one-pager |
| L3 | `https://lumahoops.org/research` | 2026-12-08 | 44,395 | `5d1e68ac708b701bd7dd668e4c34aa2bb59a8ced2ec0dd247f5b35b0320c5a68` | Research index |
| L4 | `https://lumahoops.org/research/expected-box-value-rapm` | 2026-12-08 | 279,373 | `2430f81fb6f5da4a3a02047ecf3fe445e92da0d729001580202c35dcc819884b` | EBV-RAPM note (2026-10-09) |
| L5 | `https://lumahoops.org/research/possession-by-possession-fundamentalism` | 2026-12-08 | 143,992 | `b27017f91351035de642afbeb9567481bf63570861de4dcab2ae7b229865b3e1` | 8-component decomposition note (2026-10-10) |
| L6 | `https://lumahoops.org/changelog` | 2026-12-08 | 45,359 | `7ccf37cf30a44425887c372c15073d3f7259f90f2ef0f49d48811a0e82be8791` | Version history & CC BY 4.0 license |

### 1.2 Documented vs. Inferred / Original / Unknown Classification

Per [PROJECT_PLAN.md §8](../PROJECT_PLAN.md#r2--methodology-replication), every architectural element is labeled explicitly:

| Element | Class | Source / Basis |
| --- | --- | --- |
| Possession-scarcity Expected Box Value (EBV) pricing of actions relative to league-average PPP | **Documented** | L1, L4: average possession value (~1.16 PPP in 2025-26), missed 3 (-0.86), OReb (+0.86), assisted 2 (+0.84 split shooter/passer), steal (~+1.30 = opponent possession erased + transition surplus) |
| Bayesian prior-informed RAPM using EBV directly as prior inside the solve (not z-scored post-hoc) | **Documented** | L1, L4: `ARC = individual skill (EBV) + lineups (RAPM residual)` from a single solve |
| Side-specific prior scaling fit inside the solve (how much 1 point of EBV is worth on court for O and D) | **Documented** | L1: *"The model also sets, inside the same solve, how much a point of box-score valuation is worth on the court, for offense and for defense."* |
| Exact 8-component additive tree (`O/D` x `{Shot Value: Selection + Conversion, Possession Value: Generation + Retention}`) | **Documented** | L1, L5: Offensive/Defensive conversion, Offensive/Defensive shot selection, Offensive rebounds, Forced turnovers, Ball security, Defensive rebounds |
| Neutral-rotation-player baseline (`0.0 = average possession`; unweighted player mean negative) | **Documented** | L1, L2, L4: possession-weighted mean is 0.0; unweighted roster mean is negative |
| Multi-season time decay with longer box memory than lineup memory (Live view: ~6-season box half-life, ~2-season lineup half-life) | **Documented** | L1: Live view section |
| LOKI predictive framework: covariant subskills, aging curves, time decay, team context, feeding predictive EBV-RAPM | **Documented** | L2: LOKI one-pager |
| Telescoping Markov possession-state accounting identity for exact team-level conservation | **Original** | BIL's exact closed-form accounting tree ensuring team-summed EBV reconciles to empirical ORtg/DRtg without double-counting |
| Exact assist/shooter credit split ($\alpha_{\text{ast}} = 0.25$, ablation $\{0.0, 0.40\}$) | **Original** | L1/L4 note assisted makes split credit between shooter and passer; exact fraction is **Unknown** |
| Defensive box-to-lineup residual allocation across 5 on-court defenders for D-Shot Value & team D-Possession Value | **Original** | LUMA's defensive box-prior formula is **Unknown** (and noted as under rebuild in ARC v4.0) |
| Bounded 28-subskill LOKI catalog & Ledoit-Wolf empirical Bayes multivariate normal shrinkage | **Original** | L2 mentions ">100 skills" without disclosing the list or covariance estimator (**Unknown**) |
| Piecewise-linear delta-method aging curves & teammate-context linear adjustment | **Original** | Functional forms are **Unknown** in L2 |
| Strict pre-`2023-07-01` frozen parent parameters for 2023–25 Gold and 2025–26 Silver | **Original** | BIL data-period and leakage policy (consistent with M11a/M11b) |

---

## 2. Canonical Data Warehouse Inputs

M11c reuses BIL's `#171`-verified canonical warehouse across all 19 registered seasons (`2004–10, 2012, 2014–16, 2018–25`, via `bil.models.lebron.luck.season_sources` and `BOX_PINS`):

1. **Canonical PBP & possession ledger** (`data/processed/<label>/<pilot_build>/`):
   - `possession.parquet`: `game_id, stream_revision, possession_seq, period, start_seq, end_seq, offense_team_id, defense_team_id, end_reason, status`
   - `event.parquet`: `game_id, stream_revision, seq, period, remaining_ms, elapsed_ms, kind, team_id, home_delta, away_delta, source_event_id`
   - `event_actor.parquet`: `game_id, stream_revision, seq, slot, role, player_id, team_id` (verified identical across v2 2004–24 and v3 2025–26: `shot` slot 1=shooter, 2=assister, 3=blocker; `turnover` slot 1=committer, 2=stealer; `rebound` slot 1=rebounder; `foul` slot 1=fouler, 2=fouled; `free_throw` slot 1=shooter)
   - `game.parquet`: `game_id, season_start_year, season_type, game_date, home_team_id, away_team_id`
   - `stint.parquet` & `lineup.parquet`
2. **Canonical RAPM model rows** (`data/processed/<label>/<row_set>/model_row.parquet`):
   - Stable-lineup possession rows with `#138` scoreless ownership and `#24` pre-possession game-state context (`CONTEXT_COLUMNS`).
3. **Shot chart details** (`data/raw/<label>/<box_dir>/shotdetail_<year>.tar.xz` and `shotdetail_po_<year>.tar.xz`):
   - Present for all 19 canonical seasons; joins to `event.parquet` on `(game_id, source_event_id == GAME_EVENT_ID)` with 100.00% match rate in 2022–23 and 99.51% in 2025–26.
   - Supplies `SHOT_ZONE_BASIC` (`Restricted Area`, `In The Paint (Non-RA)`, `Mid-Range`, `Left Corner 3`, `Right Corner 3`, `Above the Break 3`, `Backcourt`), `SHOT_DISTANCE`, and `SHOT_TYPE`.
4. **Box game logs & player ages**:
   - `player_game_logs.parquet` (`BOX_PINS`, 2003–25) for traditional box-regression comparator and historical cold-start context.
   - `data/processed/player-age-v2-2026-11-29/player_age.parquet` (`player_id, birth_date, first_season`) for LOKI aging curves.

**Data-period boundary (strict):** Every fitted parameter (action-EV pricing tables for forecasting clocks, RAPM ridge penalties $\lambda_O, \lambda_D$, prior scales $s_O, s_D$, subskill decay half-lives, aging curves, team-context weights, and cross-skill covariance $\Sigma_0$) is estimated strictly on games with `game_date < 2023-07-01`. Evaluation seasons (`2023–25` Gold, `2025–26` Silver) freeze all fitted parents and perform strictly causal pre-cutoff filtering/updating.

---

## 3. Possession-Scarcity EBV Accounting Tree (`#364`)

### 3.1 Shot Zones

Every field goal attempt is mapped to one of **6 canonical shot zones** $z \in \mathcal{Z}$:
1. `rim` (`Restricted Area`)
2. `paint` (`In The Paint (Non-RA)`)
3. `midrange` (`Mid-Range`)
4. `corner3` (`Left Corner 3`, `Right Corner 3`)
5. `atb3` (`Above the Break 3`, `Backcourt`)
6. `fallback_2pt` / `fallback_3pt` (only for the `<0.5%` PBP shots missing from `shotdetail`, inferred from scoring delta or default 2PT)

### 3.2 Empirical Possession-State Pricing

For any pricing parent $P$ (for descriptive ARC: the target season itself; for strict daily as-of ARC/LOKI: the immediately preceding finished regular+playoff season, or the frozen 2022–23 parent for 2023–25 / 2025–26 evaluation), we compute directly from accepted canonical possessions:

- $\mu = \mathbb{E}[Y_p]$: league-average points per possession (PPP).
- $\mu_{\text{trans}} = \mathbb{E}[Y_{p+1} \mid \text{prev ended in live-ball steal}]$: expected PPP on the possession immediately following a live-ball steal, giving transition surplus $\Delta_{\text{trans}} = \mu_{\text{trans}} - \mu$.
- $p_{\text{oreb}}(z)$: league-average offensive rebound probability after a missed shot in zone $z$ (and $p_{\text{oreb,ft}}$ after a missed final free throw).
- $V_{\text{oreb}} = \mathbb{E}[Y_{\text{rem}} \mid \text{OReb}]$: expected remaining points in the possession immediately after an offensive rebound.
- $p_{\text{make}}(z)$: league-average make probability in zone $z$, with point value $v(z) \in \{2, 3\}$.
- $V_{\text{miss}}(z) = p_{\text{oreb}}(z) \cdot V_{\text{oreb}}$: expected continuation value of a missed shot in zone $z$ prior to knowing who rebounds it.
- $x\text{PTS}(z) = p_{\text{make}}(z) \cdot v(z) + (1 - p_{\text{make}}(z)) \cdot V_{\text{miss}}(z)$: full expected possession value of taking a shot in zone $z$.
- $x\text{PTS}_{\text{ft\_trip}}(k)$: expected points of a $k$-shot free-throw trip ($k \in \{1, 2, 3\}$) including final-miss OReb continuation, estimated empirically from FT make rate $p_{\text{ft}}$ and $p_{\text{oreb,ft}} V_{\text{oreb}}$.

### 3.3 Exact Telescoping Event Values & 8-Component Additive Tree

Consider an accepted possession $p$ with actual points $Y_p$, offensive lineup $\mathcal{O}_p$ (5 players), and defensive lineup $\mathcal{D}_p$ (5 players). We decompose $Y_p - \mu$ into **exact additive offensive channels** and **exact additive defensive channels** such that summing across all players on the floor reconciles to team scoring margin per 100 possessions:

#### Offensive Tree (`O-EBV`)
Every offensive terminal/continuation event $e \in p$ is decomposed into four leaf channels:

1. **`o_shot_selection`** (Shot Value — Selection):
   - On each FGA in zone $z$: $x\text{PTS}(z) - \mu$.
   - On each free-throw trip (drawn foul): $x\text{PTS}_{\text{ft\_trip}}(k) - \mu$ (for non-and-1 trips) or $p_{\text{ft}} \cdot 1$ (for and-1 bonus FT).
   - Credited to shooter (or split $(1 - \alpha_{\text{ast}})$ shooter / $\alpha_{\text{ast}}$ passer on assisted shots; primary $\alpha_{\text{ast}} = 0.25$, ablation $\alpha_{\text{ast}} \in \{0.0, 0.40\}$).
2. **`o_shot_conversion`** (Shot Value — Conversion):
   - On a made FGA in zone $z$: $v(z) - x\text{PTS}(z)$, split $(1 - \alpha_{\text{ast}})$ shooter / $\alpha_{\text{ast}}$ passer if assisted (100% shooter if unassisted).
   - On a missed FGA in zone $z$: $V_{\text{miss}}(z) - x\text{PTS}(z) = -p_{\text{make}}(z)(v(z) - V_{\text{miss}}(z))$ to shooter.
   - On each free-throw trip: $\text{FTM}_{\text{trip}} + \mathbb{I}[\text{last missed}] \cdot V_{\text{miss,ft}} - x\text{PTS}_{\text{ft\_trip}}(k)$ to FT shooter.
3. **`o_poss_generation`** (Possession Value — Generation / Offensive Rebounds):
   - On each missed FGA / final FT that yields an offensive rebound: $+(\mu_{\text{oreb\_actual}} - V_{\text{miss}}(z))$ where $\mu_{\text{oreb\_actual}} = V_{\text{oreb}}$; if the miss ends in a defensive rebound: $-V_{\text{miss}}(z)$ absorbed by the team rebound balance (allocated equally across the 4 non-shooting teammates + shooter, or directly so that team-summed O-Gen = $\sum \text{OReb} \cdot (V_{\text{oreb}} - V_{\text{miss}}) - \sum \text{DReb\_opp} \cdot V_{\text{miss}}$).
   - Crucially, an offensive rebound resets the possession state to $V_{\text{oreb}}$, so the subsequent shot/turnover on the extended possession is priced relative to $V_{\text{oreb}}$ rather than $\mu$! Thus:
     $$\text{selection} + \text{conversion} + \text{oreb\_step} = Y_p - \mu \quad \text{identically on every shot/rebound sequence!}$$
4. **`o_poss_retention`** (Possession Value — Retention / Ball Security):
   - On a dead-ball turnover (no `slot=2` stealer): $-\mu$ (or $-V_{\text{oreb}}$ if after an OReb) to the turnover committer.
   - On a live-ball turnover (`slot=2` stealer present): $-(\mu + \Delta_{\text{trans}})$ to the turnover committer.
   - Plus a league-zero-sum **transition-start credit** $+\Delta_{\text{trans}}/5$ to the 5 offensive players on any possession that starts immediately after an opponent steal (so the offense is not penalized for starting at $\mu_{\text{trans}}$ rather than $\mu$, and the team sum over a game reconciles identically to actual points minus $\mu \times \text{poss}$!).

#### Defensive Tree (`D-EBV`)
Because box-score defensive events (steals, defensive rebounds, blocks, personal fouls) capture only part of defensive impact while opponent shot selection and opponent shot conversion occur against the 5-man defense, `D-EBV` uses the exact mirror of the offensive possession accounting:

1. **`d_poss_generation`** (Forced Turnovers):
   - Live-ball steal: $+(\mu + \Delta_{\text{trans}})$ to the stealer (`slot=2`).
   - Non-steal forced turnover (charge, 24-sec violation, bad pass out of bounds): $+\mu / 5$ to each of the 5 on-court defenders.
2. **`d_poss_retention`** (Defensive Rebounds):
   - Individual defensive rebound: $+(V_{\text{oreb}} - V_{\text{miss}})$ to the rebounder (`slot=1` on defense), offset by $-V_{\text{miss}}/5$ per on-court defender on allowed offensive rebounds (and team-rebound balance so that team-summed D-Reb value equals exact defensive-rebounding points saved relative to league expectation).
3. **`d_shot_selection`** (Defensive Shot Selection):
   - On every opponent FGA in zone $z$ or non-and-1 FT trip: $-(\text{selection value}) / 5$ to each of the 5 on-court defenders (with personal fouls on shooting fouls attributing a preregistered share $\alpha_{\text{foul}} = 0.50$ of the foul's FT-trip selection cost to the fouler `slot=1` and $0.50/5$ to the 5 defenders).
4. **`d_shot_conversion`** (Defensive Shot Conversion):
   - Blocked shot (`slot=3` present on a missed FGA): the blocker receives direct individual credit $+p_{\text{make}}(z)(v(z) - V_{\text{miss}}(z))$ (preventing an expected make), and the remaining opponent conversion residual on each shot is shared across the 5 on-court defenders (so that team-summed D-Conversion = $-\sum \text{opp\_shot\_conversion}$).

### 3.4 Exact Conservation Identity (Falsification Gate for `#364`)

On every team-season (and every game), summing all player offensive channel totals and dividing by team offensive possessions $\times 100$ MUST satisfy:
$$\frac{100}{N_{\text{off}}} \sum_{i} \left(\text{O-ShotSel}_i + \text{O-ShotConv}_i + \text{O-PossGen}_i + \text{O-PossRet}_i\right) = \text{ORtg}_{\text{team}} - 100\mu$$
and symmetrically on defense:
$$\frac{100}{N_{\text{def}}} \sum_{i} \left(\text{D-ShotSel}_i + \text{D-ShotConv}_i + \text{D-PossGen}_i + \text{D-PossRet}_i\right) = 100\mu - \text{DRtg}_{\text{team}}$$
up to period-end / scoreless-truncation edge cases (which we track explicitly in an `end_of_period` residual and verify total conservation tolerance `< 0.25 pts/100` across all 19 seasons, and `< 1e-9` exact additivity between parent and child nodes for every player).

### 3.5 Player Per-100 Rate & Small-Sample Stabilization

For player $i$ with $N_{O,i}$ offensive possessions and $N_{D,i}$ defensive possessions in the window:
- Raw per-100 channel values are $c_{i,k} = 100 \cdot \text{Total}_{i,k} / N_i$.
- To prevent extreme noise for low-possession players when entering RAPM as a prior, each channel is shrunk toward the neutral-rotation baseline (`0.0`) with prior pseudocount $K_{\text{ebv}}$ possessions (selected on pre-2023 folds, grid $K_{\text{ebv}} \in \{100, 250, 500, 1000\}$; exact additivity is preserved because every channel uses the same shrinkage factor $\frac{N_i}{N_i + K_{\text{ebv}}}$!).
- **Strict daily as-of clock:** For any target date $d$, player totals include ONLY games with `game_date < d`, priced with the strictly prior finished-season parent $P(s-1)$ (frozen at 2022–23 for evaluation seasons).

---

## 4. ARC: Expected Box Value Prior RAPM (`#365`)

### 4.1 Model Formulation

On canonical RAPM possession rows (weighted by time-decay $w_p$, with pre-possession game-state controls $c_p \in \mathbb{R}^{|\text{CONTEXT}|}$), let $\text{EBV}_{O,i}$ and $\text{EBV}_{D,i}$ be player $i$'s stabilized bottom-up offensive and defensive Expected Box Values (per 100 possessions).

ARC solves the prior-centered weighted ridge problem:
$$\min_{\mu, \gamma, s_O, s_D, \delta_O, \delta_D} \sum_{p} w_p \left( y_p - \mu - \gamma^\top c_p - \sum_{i \in \mathcal{O}_p} (s_O \text{EBV}_{O,i} + \delta_{O,i}) + \sum_{j \in \mathcal{D}_p} (s_D \text{EBV}_{D,j} + \delta_{D,j}) \right)^2 + \lambda_O \|\delta_O\|_2^2 + \lambda_D \|\delta_D\|_2^2$$

Notice two critical properties:
1. **Joint prior scaling ($s_O, s_D$):** Including the two scalar covariates $z_{O,p} = \sum_{i \in \mathcal{O}_p} \text{EBV}_{O,i}$ and $z_{D,p} = -\sum_{j \in \mathcal{D}_p} \text{EBV}_{D,j}$ unpenalized inside the exact same sparse ridge solve directly implements LUMA's documented mechanism (*"The model also sets, inside the same solve, how much a point of box-score valuation is worth on the court, for offense and for defense"*, L1). We also test an ablation fixing $s_O = s_D = 1.0$.
2. **Exact tree decomposition (`< 1e-9`):** For every player $i$:
   - $\text{O-ARC}_i = s_O \cdot (\text{o\_shot\_selection}_i + \text{o\_shot\_conversion}_i + \text{o\_poss\_generation}_i + \text{o\_poss\_retention}_i) + \delta_{O,i}$
   - $\text{D-ARC}_i = s_D \cdot (\text{d\_shot\_selection}_i + \text{d\_shot\_conversion}_i + \text{d\_poss\_generation}_i + \text{d\_poss\_retention}_i) + \delta_{D,i}$
   - $\text{ARC}_i = \text{O-ARC}_i + \text{D-ARC}_i$
   where $\delta_{O,i}, \delta_{D,i}$ are the `o_rapm_residual` and `d_rapm_residual` ("lineups") terms.

### 4.2 Centering & Hyperparameter Selection

- **Neutral-rotation centering (`0.0`):** After each solve, `o_arc` and `d_arc` are centered so the possession-weighted mean across active players is `0.0` (absorbing the shift into $\mu$). Cold-start / unseen players receive `cold = (cold_o, cold_d)` estimated as the pre-2023 mean of rookie/low-exposure players (matching M11 native view rules).
- **Development selection (strictly `< 2023-07-01`):**
  - Regularization grid: $\lambda_O, \lambda_D \in \{1000, 2000, 4000, 8000, 16000\}$ (side-specific).
  - Multi-season decay (for daily as-of ARC): lineup half-life $h_{\text{lineup}} \in \{1.5, 2.0, 3.0\}$ seasons, EBV box half-life $h_{\text{box}} \in \{3.0, 6.0\}$ seasons (mirroring L1's Live view).
  - Selected on chronological 2021–22 and 2022–23 development folds by regular-season possession MSE.
- **Matched box-regression comparator (`arc_box_reg`):** Identical RAPM rows, weights, controls, and $(\lambda_O, \lambda_D)$, replacing the bottom-up EBV prior with a Ridge-regressed box-score SPM prior fit to pre-cutoff RAPM targets using standard per-100 box features (`pts, fga, fg3a, fta, oreb, dreb, ast, tov, stl, blk, pf`).

---

## 5. LOKI: Covariant Subskill Projection & Predictive EBV-RAPM (`#366`)

### 5.1 Bounded Subskill Catalog (24 Core Subskills, 16-GB Safe)

To capture granular basketball skill covariance within BIL's 16-GB Apple Silicon budget without unbounded grid search, LOKI models **$M = 24$ standardized per-100 / efficiency subskills** computed strictly from canonical PBP + `shotdetail`:

| Group | Subskills ($M = 24$) |
| --- | --- |
| Shot-zone frequency (per 100 O-poss) | `rim_att_100`, `paint_att_100`, `mid_att_100`, `c3_att_100`, `atb3_att_100`, `ft_trips_100` (6) |
| Shot-zone efficiency (make rate) | `rim_fg_pct`, `paint_fg_pct`, `mid_fg_pct`, `c3_fg_pct`, `atb3_fg_pct`, `ft_pct` (6) |
| Playmaking & ball security (per 100 O-poss) | `ast_100`, `live_tov_100`, `dead_tov_100`, `oreb_100` (4) |
| Defensive box & on-court channels (per 100 D-poss) | `stl_100`, `blk_100`, `dreb_100`, `pf_100`, `d_opp_rim_freq_100`, `d_opp_3p_freq_100`, `d_opp_efg_diff`, `d_team_tov_forced_100` (8) |

All 24 subskills are directly priced by the `#364` action-EV tree into projected `O-EBV` and `D-EBV` without any opaque regression layer!

### 5.2 Time Decay, Aging Curves, and Team Context

1. **Stat-specific exponential recency decay:** For each subskill $m \in \{1,\dots,M\}$, player $i$'s exponentially decayed effective sample size $n_{i,m}(d)$ and weighted mean $\bar{z}_{i,m}(d)$ over all games strictly before date $d$ use decay factor $\rho_m^{\Delta t}$ (in game-days / seasons), with $\rho_m$ selected per subskill on pre-2023 next-season prediction MSE.
2. **Empirical aging curves:** Delta-method piecewise-linear aging curves $\Delta_m(\text{age})$ (knots at ages 21, 24, 27, 30, 33, 36) estimated strictly on pre-2023 consecutive player-seasons using `player-age-v2-2026-11-29/player_age.parquet`. Missing birthdates default to league-average age (26.0, zero aging shift).
3. **Team-context adjustment:** Linear adjustment on teammate-average offensive usage/spacing (excluding player $i$) and team pace, fit strictly on pre-2023 data, adjusting observed rate subskills to a neutral-team context before projection.

### 5.3 Regularized Covariant Cross-Skill Shrinkage

Let $\bar{\mathbf{z}}_i \in \mathbb{R}^M$ be player $i$'s time-decayed, context-adjusted subskill vector (centered to league mean $\boldsymbol{\mu}_0$) with diagonal sampling-variance matrix $\mathbf{D}_i = \text{diag}(\sigma^2_{\text{within}, m} / n_{i,m})$.

- **Between-player prior covariance $\mathbf{\Sigma}_0 \in \mathbb{R}^{M \times M}$:** Estimated strictly on pre-2023 player-seasons (weighted by exposure) using **Ledoit-Wolf shrinkage** toward the diagonal target (plus positive-definite floor $\epsilon I$):
  $$\hat{\mathbf{\Sigma}}_0 = (1 - \alpha_{\text{LW}}) \mathbf{S}_{\text{between}} + \alpha_{\text{LW}} \cdot \text{diag}(\mathbf{S}_{\text{between}})$$
- **Empirical Bayes Multivariate Normal posterior:**
  $$\hat{\boldsymbol{\theta}}_i = \left(\hat{\mathbf{\Sigma}}_0^{-1} + \mathbf{D}_i^{-1}\right)^{-1} \left(\hat{\mathbf{\Sigma}}_0^{-1} \boldsymbol{\mu}_{\text{age}, i} + \mathbf{D}_i^{-1} \bar{\mathbf{z}}_i\right)$$
  where $\boldsymbol{\mu}_{\text{age}, i}$ is the age-adjusted population prior (rookies/cold-start players have $\mathbf{D}_i^{-1} = \mathbf{0}$ and smoothly receive $\boldsymbol{\mu}_{\text{age}, i}$).
- **Compute & memory bound:** $M = 24$, so $\hat{\mathbf{\Sigma}}_0$ is $24 \times 24$ (4.6 KB!). Inverting a $24 \times 24$ SPD matrix for 600 active players per snapshot takes `< 5 ms` per date and `< 50 MB` peak RAM—comfortably within BIL's 16-GB Apple Silicon budget.
- **Diagonal ablation arm (`loki_diag`):** Replaces $\hat{\mathbf{\Sigma}}_0$ with $\text{diag}(\hat{\mathbf{\Sigma}}_0)$ on the exact same 24 subskills, decay rates, aging curves, and RAPM solve.

### 5.4 Predictive EBV-RAPM Blend

Projected subskills $\hat{\boldsymbol{\theta}}_i(d)$ are mapped deterministically through `#364`'s dated action-EV pricing table into predictive `O-EBV_pred` and `D-EBV_pred` (preserving the exact 8-component additive tree). These enter `#365`'s multi-season time-decayed EBV-RAPM solver strictly using possessions with `game_date < d`, producing strict daily as-of **LOKI** ratings (`o_loki`, `d_loki`, `loki`, plus full additive decomposition and `uncertainty_std`), centered to `0.0` possession-weighted mean.

---

## 6. Unknowns Register

| ID | Unknown | Primary BIL Choice (Original) | Bounded Ablation / Verification |
| --- | --- | --- | --- |
| U1 | Exact assist/shooter credit split on assisted FGM | $\alpha_{\text{ast}} = 0.25$ | Ablation $\alpha_{\text{ast}} \in \{0.0, 0.40\}$ on pre-2023 dev |
| U2 | Defensive box-prior allocation for opponent shot mix & conversion | Individual credit for STL/DREB/BLK/foul + equal 5-man on-court residual | Verified by exact team DRtg conservation (`< 0.25 pts/100`) |
| U3 | Exact ridge penalties $(\lambda_O, \lambda_D)$ and prior scaling ($s_O, s_D$) | Jointly fit $(s_O, s_D)$ + dev-selected $(\lambda_O, \lambda_D)$ | Ablation $s_O = s_D = 1.0$; matched `arc_box_reg` comparator |
| U4 | Exact LOKI subskill list & covariance estimator | 24 PBP+shotdetail subskills + Ledoit-Wolf MVN posterior | `loki_diag` (diagonal covariance) + M9 DARKO comparator |
| U5 | Aging curve & team-context functional forms | Piecewise-linear delta-method aging + linear teammate context | Ablations: aging off, team-context off |
| U6 | LUMA's exact cold-start prior for unseen rookies | Pre-2023 rookie/low-exposure mean `(cold_o, cold_d)` | Verified finite on all rookies & M11 cold-start checks |

---

## 7. Preregistered M11 Validation & Ablation Contract (`#367`)

1. **Freeze-first rule:** Before scoring any 2023–25 Gold or 2025–26 Silver possession, commit `docs/research/arc-loki-freeze-v1.json` containing SHA-256 hashes of all code under `src/bil/models/arc_loki/`, action-EV pricing parents, ARC/LOKI hyperparameters, and manifest digests.
2. **Shared M11 harness (`#347`):** Evaluate strict daily as-of **LOKI** (`loki`) and **ARC** (`arc`) on `outer_gold_2023_25` (*previously inspected*) and `silver_2025_26` (*development-exposed*) across:
   - Regular-season possession MSE (`context_matched` primary, `context_calibrated`, `native`, `var_mse`, `bias_sq`, game-clustered 95% paired CIs)
   - Actual-minutes diagnostic game margin RMSE & log loss
   - Pregame projected-minutes game margin RMSE & log loss
   - Calibration, year-to-year stability, rookie/low-minute slices, and next-season independent RAPM prediction
3. **Preregistered mechanism ablations:**
   - **Prior mechanism:** `arc` (bottom-up EBV prior) vs. `arc_box_reg` (opaque box-to-RAPM linear regression prior) on identical RAPM rows/penalties
   - **Covariant subskills:** `loki` (Ledoit-Wolf covariant MVN) vs. `loki_diag` (diagonal/independent) vs. M9 `darko_dpm`
   - **Context & aging layers:** `loki_no_aging` (aging off) and `loki_no_context` (team context off)
   - **Descriptive vs. as-of:** descriptive season ARC vs. strict daily as-of ARC/LOKI (stability diagnostics only)
4. **Zero-label rule & optional post-freeze diagnostic:** Published `lumahoops.org` ARC/LOKI ratings are NEVER used for training, tuning, or model selection. Strictly *after* committing `arc-loki-freeze-v1.json`, an optional post-freeze agreement diagnostic may compare aggregate historical ratings against LUMA's CC BY 4.0 open-data releases (attributed to LUMA Basketball Research; agreement is descriptive only and not evidence of accuracy, per Project Plan Rule 5).
5. **Falsification:** Every negative ablation is reported faithfully in `docs/research/arc-loki-validation.md`. Only mechanisms showing reproducible out-of-sample gains (or matched accuracy with strictly superior additive explainability) advance to `M12` (`#48`).
