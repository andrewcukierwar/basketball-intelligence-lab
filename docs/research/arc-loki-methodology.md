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
| Bounded 24-subskill LOKI catalog & Ledoit-Wolf empirical Bayes multivariate normal shrinkage | **Original** | L2 mentions ">100 skills" without disclosing the list or covariance estimator (**Unknown**) |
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
Let $V_{\text{start}}(p) = \mu_{\text{trans}}$ if possession $p$ immediately follows an opponent live-ball steal, and $V_{\text{start}}(p) = \mu$ otherwise. Every offensive terminal/continuation event $e \in p$ is decomposed into four leaf channels relative to the current possession state $V_{\text{before}}(e)$ (initialized at $V_{\text{start}}(p)$, reset to $V_{\text{oreb}}$ after each offensive rebound):

1. **`o_shot_selection`** (Shot Value — Selection):
   - On each FGA in zone $z$: $x\text{PTS}(z) - V_{\text{before}}(e)$.
   - On each non-and-1 free-throw trip ($k$ shots): $x\text{PTS}_{\text{ft\_trip}}(k) - V_{\text{before}}(e)$. On an and-1 bonus FT: $+x\text{PTS}_{\text{and1}}$ where $x\text{PTS}_{\text{and1}} = p_{\text{ft}} + (1 - p_{\text{ft}})V_{\text{miss,ft}}$.
   - Credited to shooter (or split $(1 - \alpha_{\text{ast}})$ shooter / $\alpha_{\text{ast}}$ passer on assisted makes; primary $\alpha_{\text{ast}} = 0.25$, ablation $\alpha_{\text{ast}} \in \{0.0, 0.40\}$).
2. **`o_shot_conversion`** (Shot Value — Conversion):
   - On a made FGA in zone $z$: $v(z) - x\text{PTS}(z)$, split $(1 - \alpha_{\text{ast}})$ shooter / $\alpha_{\text{ast}}$ passer if assisted (100% shooter if unassisted).
   - On a missed FGA in zone $z$: $V_{\text{miss}}(z) - x\text{PTS}(z) = -p_{\text{make}}(z)(v(z) - V_{\text{miss}}(z))$ to shooter.
   - On each free-throw trip: $\text{FTM}_{\text{trip}} + \mathbb{I}[\text{last missed}] \cdot V_{\text{miss,ft}} - x\text{PTS}_{\text{ft\_trip}}(k)$ (and $\text{FTM} + \mathbb{I}[\text{missed}] \cdot V_{\text{miss,ft}} - x\text{PTS}_{\text{and1}}$ for an and-1 bonus FT) to FT shooter.
3. **`o_poss_generation`** (Possession Value — Generation / Offensive Rebounds):
   - On a missed FGA / final FT recovered by the offense (OReb): $+(V_{\text{oreb}} - V_{\text{miss}}(z))$ to the offensive rebounder (`slot=1`). The possession state resets to $V_{\text{before}} = V_{\text{oreb}}$.
   - On a missed FGA / final FT recovered by the defense (DReb): $-V_{\text{miss}}(z)$ allocated equally ($-V_{\text{miss}}(z)/5$) across the 5 on-court offensive players as the missed-rebound opportunity balance.
   - Check: on every shot-rebound sequence, `selection + conversion + oreb_step` telescopes identically to $Y_p - V_{\text{start}}(p)$!
4. **`o_poss_retention`** (Possession Value — Retention / Ball Security):
   - On a dead-ball turnover (no `slot=2` stealer): $-V_{\text{before}}(e)$ to the turnover committer (`slot=1`).
   - On a live-ball turnover (`slot=2` stealer present): $-(V_{\text{before}}(e) + \Delta_{\text{trans}})$ to the turnover committer (`slot=1`).

#### Defensive Tree (`D-EBV`)
`D-EBV` is the exact sign-reversed mirror of every offensive event on possession $p$ so that on every possession $p$, $\sum_{i \in \mathcal{O}_p} \text{O-EBV}_{p,i} + \sum_{j \in \mathcal{D}_p} \text{D-EBV}_{p,j} = 0$ identically (with the sole cross-possession transfer $\pm \Delta_{\text{trans}}$ balancing between Team B's steal on possession $p$ and Team B's ensuing transition offense on possession $p+1$):

1. **`d_poss_generation`** (Forced Turnovers):
   - Live-ball steal: $+(V_{\text{before}}(e) + \Delta_{\text{trans}})$ to the stealer (`slot=2`).
   - Dead-ball / non-steal forced turnover: $+V_{\text{before}}(e) / 5$ to each of the 5 on-court defenders.
2. **`d_poss_retention`** (Defensive Rebounds):
   - Individual defensive rebound on a missed FGA / final FT: $+V_{\text{miss}}(z)$ to the defensive rebounder (`slot=1` on defense; exact mirror of offensive $-V_{\text{miss}}(z)$).
   - Allowed offensive rebound: $-(V_{\text{oreb}} - V_{\text{miss}}(z)) / 5$ to each of the 5 on-court defenders (exact mirror of offensive $+(V_{\text{oreb}} - V_{\text{miss}}(z))$).
3. **`d_shot_selection`** (Defensive Shot Selection):
   - On every opponent FGA in zone $z$: $-(x\text{PTS}(z) - V_{\text{before}}(e)) / 5$ to each of the 5 on-court defenders.
   - On opponent FT trips: shooting fouler (`slot=1`) receives $-\alpha_{\text{foul}} \cdot \text{sel}_{\text{ft}}$ (primary $\alpha_{\text{foul}} = 0.50$) and the 5 on-court defenders split $-(1 - \alpha_{\text{foul}}) \cdot \text{sel}_{\text{ft}} / 5$ (exact mirror of offensive FT selection).
4. **`d_shot_conversion`** (Defensive Shot Conversion):
   - On a blocked shot (`slot=3` present on a missed FGA): the blocker receives direct credit $+p_{\text{make}}(z)(v(z) - V_{\text{miss}}(z))$ (exact mirror of the shooter's miss conversion debit!).
   - On all other opponent FGA / FT outcomes: $-\text{conversion} / 5$ to each of the 5 on-court defenders (exact mirror of offensive conversion).

### 3.4 Exact Conservation Identity (Falsification Gate for `#364`)

Because every event telescopes from $V_{\text{start}}(p)$ to $0$ (plus $\pm \Delta_{\text{trans}}$ on live-ball steals), summing all player offensive and defensive channel totals over any team's accepted non-period-end possessions satisfies two exact identities:

1. **Per-side identity (with explicit transition-start transfer):**
   $$\frac{100}{N_{\text{off}}} \sum_{i} \text{O-EBV}_i = (\text{ORtg}_{\text{team}} - 100\mu) - \frac{100 \Delta_{\text{trans}}}{N_{\text{off}}} \left(n_{\text{live\_tov,off}} + n_{\text{trans\_start,off}}\right)$$
   $$\frac{100}{N_{\text{def}}} \sum_{i} \text{D-EBV}_i = (100\mu - \text{DRtg}_{\text{team}}) + \frac{100 \Delta_{\text{trans}}}{N_{\text{def}}} \left(n_{\text{steal,def}} + n_{\text{trans\_start,def}}\right)$$
   Notice why: every live-ball steal by Team B transfers $+\Delta_{\text{trans}}$ from Team B's ensuing transition offense ($n_{\text{trans\_start,off}} = n_{\text{steal,def}}$) onto Team B's triggering steal on defense, and symmetrically transfers $-\Delta_{\text{trans}}$ from Team A's ensuing transition defense ($n_{\text{trans\_start,def}} = n_{\text{live\_tov,off}}$) onto Team A's turnover on offense!
2. **Exact team-net conservation identity:** Because $n_{\text{steal,def}} = n_{\text{trans\_start,off}}$ and $n_{\text{live\_tov,off}} = n_{\text{trans\_start,def}}$ within every game (up to period-end steals with no ensuing possession), summing raw offensive and defensive EBV across a team's roster cancels the transition transfer identically:
   $$\sum_i \text{O-EBV}_i + \sum_i \text{D-EBV}_i = (\text{PTS}_{\text{off}} - \text{PTS}_{\text{def}}) - (N_{\text{off}} - N_{\text{def}})\mu$$
   Dividing by the shared possession denominator $\bar{N} = (N_{\text{off}} + N_{\text{def}})/2$ yields the shared-denominator net points per 100 possessions. To recover standard `ORtg - DRtg` directly from separate per-100 rates, subtract the exact possession-count imbalance term:
   $$\frac{100}{N_{\text{off}}}\sum_i \text{O-EBV}_i + \frac{100}{N_{\text{def}}}\sum_i \text{D-EBV}_i - 100\Delta_{\text{trans}}(n_{\text{steal,def}} + n_{\text{live\_tov,off}})\left(\frac{1}{N_{\text{def}}} - \frac{1}{N_{\text{off}}}\right) = \text{ORtg}_{\text{team}} - \text{DRtg}_{\text{team}}$$
   (tolerance `< 0.25 pts/100` for period-end edge cases). Every player's parent/child node sum (`O-Shot + O-Poss == O-EBV`, `D-Shot + D-Poss == D-EBV`) must hold to `< 1e-9`.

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

### 4.2 Clocks, Centering, and Hyperparameter Selection

- **Fit vs. Freeze separation across clocks (consistent with ADR-0060):**
  - **Descriptive season ARC:** Fits $(\mu, \gamma, s_O, s_D, \delta_O, \delta_D)$ jointly on the target season's possessions (non-causal retrospective summary, stability diagnostics only).
  - **Development ARC (`< 2023-07-01`):** Fits $(s_O, s_D)$ jointly inside the pre-2023 development solves and selects $(\lambda_O, \lambda_D, K_{\text{ebv}}, h_{\text{lineup}}, h_{\text{box}})$ on chronological 2021–22 and 2022–23 development folds by regular-season possession MSE. The final pre-`2023-07-01` parent freezes $(s_O^*, s_D^*, \lambda_O^*, \lambda_D^*, K_{\text{ebv}}^*, h_{\text{lineup}}^*, h_{\text{box}}^*)$.
  - **Strict daily as-of evaluation ARC / LOKI (`2023–25` Gold, `2025–26` Silver):** Fixes $(s_O^*, s_D^*, \lambda_O^*, \lambda_D^*, K_{\text{ebv}}^*, h_{\text{lineup}}^*, h_{\text{box}}^*)$ from the frozen pre-`2023-07-01` parent (zero hyperparameter or prior-scale refitting on 2023+ data). Each daily snapshot at date $d$ solves strictly for $(\mu, \gamma, \delta_O, \delta_D)$ using possessions with `game_date < d`.
- **Neutral-rotation centering (`0.0`) & exact player-tree additivity:** After each solve, let $\bar{o}$ and $\bar{d}$ be the possession-weighted means of raw `o_arc` and `d_arc` across active players. We subtract $\bar{o}$ from `o_rapm_residual` ($\delta_{O,i} \leftarrow \delta_{O,i} - \bar{o}$) and $\bar{d}$ from `d_rapm_residual` ($\delta_{D,i} \leftarrow \delta_{D,i} - \bar{d}$), absorbing $5(\bar{o} - \bar{d})$ into $\mu$. Because the centering shift enters `rapm_residual`, exact player-level tree additivity (`s_O * o_ebv + o_rapm_residual == o_arc`, `s_D * d_ebv + d_rapm_residual == d_arc`) holds to `< 1e-9` AND predictions are unchanged. Cold-start / unseen players receive `cold = (cold_o, cold_d)` estimated as the pre-2023 mean of rookie/low-exposure players.
- **Development selection grid (strictly `< 2023-07-01`, extended in v2 / `#460`):**
  - Regularization grid: $\lambda_O, \lambda_D \in \{1000, 2000, 4000, 8000, 16000\}$ (side-specific).
  - Multi-season decay (for daily as-of ARC): lineup half-life $h_{\text{lineup}} \in \{0.75, 1.0, 1.5, 2.0, 3.0\}$ seasons, EBV box half-life $h_{\text{box}} \in \{1.5, 2.0, 3.0, 6.0\}$ seasons, and prior pseudocount $K_{\text{ebv}} \in \{250, 500, 1000, 2000, 4000\}$ possessions.
- **Causal activity pruning (`#460`, Original, outcome-informed):** Each daily as-of snapshot on date $d$ emits a player iff they have prior history strictly before $d$ AND their most recent game occurred within `ACTIVITY_WINDOW_DAYS = 365` calendar days (`last_played_day < d` and `last_played_day >= d - 365`). This keeps the emitted snapshot universe stable (~550–620 active players) and prevents retired/inactive players from accumulating and inducing unweighted snapshot-centering level bias in M11.
- **Matched box-regression comparator (`arc_box_reg`):** Identical RAPM rows, weights, controls, and $(\lambda_O^*, \lambda_D^*)$, replacing the bottom-up EBV prior with a Ridge-regressed box-score SPM prior whose linear weights are fit strictly on `< cutoff_ord` zero-prior RAPM targets at $(\lambda_O^*, \lambda_D^*)$, with its own pre-2023 development selection of $(h_{\text{box,reg}}, K_{\text{box,reg}})$ over the identical grids and its own jointly fitted prior scales $(s_O, s_D)$ on pre-cutoff parents (`< 2021-07-01`, `< 2022-07-01`, and frozen `< 2023-07-01`).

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

All 24 subskills map deterministically into the 8 EBV leaves using the frozen pre-cutoff `#364` action-EV pricing parent $P$:
- **Shot-zone selection & conversion:** For each zone $z \in \{\text{rim, paint, mid, c3, atb3}\}$, projected attempts `att_z` and make rate $\hat{p}_z$ split assisted-make credit (frozen league assisted share $\bar{r}_{\text{ast}}(z)$ on makes only; missed-shot credits are 100% shooter-credited) as:
  - Shooter `o_shot_selection`: $\text{att}_z (1 - \alpha_{\text{ast}} \hat{p}_z \bar{r}_{\text{ast}}(z)) (x\text{PTS}(z) - \mu)$
  - Shooter `o_shot_conversion`: $\text{att}_z \left[\hat{p}_z (1 - \alpha_{\text{ast}} \bar{r}_{\text{ast}}(z))(v(z) - x\text{PTS}(z)) + (1 - \hat{p}_z)(V_{\text{miss}}(z) - x\text{PTS}(z))\right]$
  - Passer `ast_100`: adds $\alpha_{\text{ast}} \cdot \bar{v}_{\text{ast,sel}}$ to `o_shot_selection` and $\alpha_{\text{ast}} \cdot \bar{v}_{\text{ast,conv}}$ to `o_shot_conversion` (the frozen parent's league-average assisted-make selection and conversion credits), preserving exact league-average balance when subskills equal league means.
- **Free-throw trips:** Using the frozen parent's league-average trip length $\bar{k}_{\text{ft}}$ and and-1 share $p_{\text{and1}}$, projected `ft_trips_100` and $\hat{p}_{\text{ft}}$ price FT selection as $\text{ft\_trips} \cdot (\bar{x}\text{PTS}_{\text{ft}} - (1 - p_{\text{and1}})\mu)$ and FT conversion as $\text{ft\_trips} \cdot (\hat{p}_{\text{ft}} - p_{\text{ft}})(\bar{k}_{\text{ft}} - (1 - p_{\text{and1}})p_{\text{oreb,ft}} V_{\text{oreb}})$.
- **Possession channels & defense:** `oreb_100` prices at $(V_{\text{oreb}} - \bar{V}_{\text{miss}})$ (net of league-average team miss balance); `live_tov_100` at $-(\mu + \Delta_{\text{trans}})$; `dead_tov_100` at $-\mu$; `stl_100` at $+(\mu + \Delta_{\text{trans}})$; `d_team_tov_forced_100` at $+\mu$; `dreb_100` at $+\bar{V}_{\text{miss}}$; `blk_100` at $+\bar{p}_{\text{make}}(2 - \bar{V}_{\text{miss}})$; `pf_100` at $-\alpha_{\text{foul}} \cdot p_{\text{ft|pf}} \cdot \bar{s}_{\text{ft}}$ where $p_{\text{ft|pf}} = \sum \text{ft\_trips} / \sum \text{pf}$ is derived empirically from pre-cutoff subskill counts (converting total personal fouls to expected FT trips); and `d_opp_rim_freq_100`, `d_opp_3p_freq_100`, `d_opp_efg_diff` map directly via the frozen parent's zone-EV differentials and empirically derived pre-cutoff opponent FGA per 100 defensive possessions (`league_opp_fga_100 = 100 * sum(d_opp_fga) / sum(d_poss)`) into `d_shot_selection` and `d_shot_conversion` (`league_opp_efg` is taken from `ActionPricing`, with `0.54` used only as a standalone unit-test default).

### 5.2 Time Decay, Aging Curves, and Team Context

1. **Stat-specific exponential recency decay:** For each subskill $m \in \{1,\dots,M\}$, player $i$'s exponentially decayed effective sample size $n_{i,m}(d)$ and weighted mean $\bar{z}_{i,m}(d)$ over all games strictly before date $d$ use decay factor $\rho_m^{\Delta t}$ (in game-days / seasons), with $\rho_m$ selected per subskill on pre-2023 next-season prediction MSE.
2. **Empirical aging curves:** Delta-method piecewise-linear aging curves $\Delta_m(\text{age})$ (knots at ages 21, 24, 27, 30, 33, 36; ridge penalty `AGING_RIDGE = 50.0`) estimated strictly on pre-2023 consecutive player-seasons using `player-age-v2-2026-11-29/player_age.parquet`. Missing birthdates default to league-average age (26.0, zero aging shift). **Design choice:** aging is applied to the population prior mean $\boldsymbol{\mu}_{\text{age},i}$ only (observed player history is not projected forward), so aging has its largest effect on low-exposure/young players and attenuates for veterans with large sample sizes.
3. **Team-context adjustment:** Linear adjustment (`CONTEXT_RIDGE = 500.0`) on 3 strictly pre-cutoff (`game_date < d`) features: teammate-average FGA/100 (excluding player $i$), teammate-average 3PA/100 (excluding player $i$), and team pace (`sum(o_poss) / (5 * n_games)`). Linear coefficients are fit strictly on `< cutoff_ord` full-season aggregates and applied over a `CONTEXT_WINDOW_DAYS = 180` rolling window (matching the ~175-day NBA regular season length), adjusting observed rate subskills to a neutral-team context before projection.

### 5.3 Regularized Covariant Cross-Skill Shrinkage

Let $\bar{\mathbf{z}}_i \in \mathbb{R}^M$ be player $i$'s time-decayed, context-adjusted subskill vector (centered to league mean $\boldsymbol{\mu}_0$) with diagonal sampling-variance matrix $\mathbf{D}_i = \text{diag}(\sigma^2_{\text{within}, m} / n_{i,m})$.

- **Between-player prior covariance $\mathbf{\Sigma}_0 \in \mathbb{R}^{M \times M}$:** Estimated strictly on pre-cutoff player-seasons meeting `MIN_EXPOSURE_100 = 4.0` ($\ge 400$ O-poss and $\ge 400$ D-poss, weighted by exposure) using **Ledoit-Wolf shrinkage** toward the diagonal target, followed by sampling-noise diagonal de-biasing $\text{diag}_{\text{true}} = \max(\text{diag}_{\text{raw}} - 0.5 \cdot \text{avg\_noise},\; 0.15 \cdot \text{diag}_{\text{raw}})$ (`NOISE_DEBIAS_FRAC = 0.5`, `NOISE_DIAG_FLOOR = 0.15`) and a positive-definite eigenvalue floor $\epsilon I$:
  $$\hat{\mathbf{\Sigma}}_0 = (1 - \alpha_{\text{LW}}) \mathbf{S}_{\text{between}} + \alpha_{\text{LW}} \cdot \text{diag}(\mathbf{S}_{\text{between}})$$
- **Out-of-sample pre-cutoff covariant check (`#460`):** For each pre-cutoff target season $s_t$, `pop_mean`, `within_var`, $\hat{\mathbf{\Sigma}}_0$, $\text{diag}(\hat{\mathbf{\Sigma}}_0)$, and `half_lives` are fit strictly on seasons $< s_t$ before scoring $s_t$, preventing in-sample covariance leakage.
- **Empirical Bayes Multivariate Normal posterior:**
  $$\hat{\boldsymbol{\theta}}_i = \left(\hat{\mathbf{\Sigma}}_0^{-1} + \mathbf{D}_i^{-1}\right)^{-1} \left(\hat{\mathbf{\Sigma}}_0^{-1} \boldsymbol{\mu}_{\text{age}, i} + \mathbf{D}_i^{-1} \bar{\mathbf{z}}_i\right)$$
  where $\boldsymbol{\mu}_{\text{age}, i}$ is the age-adjusted population prior (rookies/cold-start players have $\mathbf{D}_i^{-1} = \mathbf{0}$ and smoothly receive $\boldsymbol{\mu}_{\text{age}, i}$).
- **Compute & memory bound (estimated; to be benchmarked in `#366`):** $M = 24$, so $\hat{\mathbf{\Sigma}}_0$ is $24 \times 24$ (4.6 KB). Inverting a $24 \times 24$ SPD matrix for ~600 active players per snapshot is estimated at `< 5 ms` per date and `< 50 MB` peak RAM—comfortably within BIL's 16-GB Apple Silicon budget.
- **Matched ablation arms (`loki_diag`, `loki_no_aging`, `loki_no_context`):** Each ablation arm fits its own pre-cutoff prior scales $(s_O, s_D)$ identically to `loki` on `< cutoff_ord` data (`< 2021-07-01`, `< 2022-07-01`, and frozen `< 2023-07-01`).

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
| U7 | Daily snapshot activity rule (`#460`, **Original, outcome-informed**) | Emit player iff `last_played_day < d` and `>= d - 365` (`ACTIVITY_WINDOW_DAYS = 365`) | Eliminates inactive-player accumulation & M11 centering bias; known trade-off (`#468`): players returning after >365 days fall back to cold-start on their return game (`actual_established_cold_minute_share` `0.00049` Gold / `0.00072` Silver) |
| U8 | LOKI empirical Bayes regularization & pricing constants (`#460`, **Original**) | `MIN_EXPOSURE_100 = 4.0`, `NOISE_DEBIAS_FRAC = 0.5`, `NOISE_DIAG_FLOOR = 0.15`, `AGING_RIDGE = 50.0`, `CONTEXT_RIDGE = 500.0`, `CONTEXT_WINDOW_DAYS = 180`, aging applied to prior mean only; `foul_ft_share` and `league_opp_fga_100` derived empirically from pre-cutoff counts | Documented & unit-tested |

---

## 7. Preregistered M11 Validation & Ablation Contract (`#367`)

1. **Freeze-first rule:** Before scoring any 2023–25 Gold or 2025–26 Silver possession, commit `docs/research/arc-loki-freeze-v1.json` containing SHA-256 hashes of all code under `src/bil/models/arc_loki/`, action-EV pricing parents, ARC/LOKI hyperparameters, and manifest digests.
2. **Shared M11 harness (`#347`):** Evaluate strict daily as-of **LOKI** (`loki`) and **ARC** (`arc`) against the frozen **M11 v1** 6-model yardstick (`#348`), **M11a xPM** (`#355`), and **M11b PULSE** (`#361`) on `outer_gold_2023_25` (*previously inspected*) and `silver_2025_26` (*development-exposed*) across:
   - Regular-season possession MSE (`context_matched` primary, `context_calibrated`, `native`, `var_mse`, `bias_sq`, game-clustered 95% paired CIs)
   - Actual-minutes diagnostic game margin RMSE & log loss
   - Pregame projected-minutes game margin RMSE & log loss
   - Calibration, year-to-year stability, rookie/low-minute slices, and next-season independent RAPM prediction
3. **Preregistered mechanism ablations:**
   - **Prior mechanism:** `arc` (bottom-up EBV prior) vs. `arc_box_reg` (opaque box-to-RAPM linear regression prior) on identical RAPM rows/penalties
   - **Covariant subskills:** `loki` (Ledoit-Wolf covariant MVN) vs. `loki_diag` (diagonal/independent) vs. M9 `darko_dpm`
   - **Context & aging layers:** `loki_no_aging` (aging off) and `loki_no_context` (team context off)
   - **Descriptive vs. as-of:** descriptive season ARC vs. strict daily as-of ARC/LOKI (stability diagnostics only)
4. **Required validation outputs:** `docs/research/arc-loki-validation.md`, an architectural gaps section documenting every **Original/Inferred** choice vs. LUMA's public documentation, and machine-readable M11 leaderboard artifacts (`docs/research/arc-loki-validation-v1.json`).
5. **Zero-label rule & optional post-freeze diagnostic:** Published `lumahoops.org` ARC/LOKI ratings are NEVER used for training, tuning, or model selection. Strictly *after* committing `arc-loki-freeze-v1.json`, an optional post-freeze agreement diagnostic may compare aggregate historical ratings against LUMA's CC BY 4.0 open-data releases (attributed to LUMA Basketball Research; agreement is descriptive only and not evidence of accuracy, per Project Plan Rule 5).
6. **Falsification:** Every negative ablation is reported faithfully in `docs/research/arc-loki-validation.md`. Only mechanisms showing reproducible out-of-sample gains (or matched accuracy with strictly superior additive explainability) advance to `M12` (`#48`).
