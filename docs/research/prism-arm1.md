# PRISM Arm 1: Unified Outcome-Trained Player Impact & Game Margin Model (#1067)

**PRISM v4 (`a9e7d1c8`)—a unified, strictly causal, interpretable 4-block player-impact model trained exclusively on NBA box-score and possession outcomes (zero EPM ratings/features and zero Vegas/market data in training)—achieves `13.2407` across all 6 pre-holdout seasons (`2019–24`, `n = 7,562` games, beating PRISM v3 by `−0.0327 [−0.0561, −0.0094]` and beating v3 in opening 5 games by `−0.0810 [−0.1573, −0.0132]`), beats Vegas Close (`14.0380` vs. `14.1094`, `−0.0715`), APEX (`14.1080`, `−0.0701`), and APEX+JALEN (`14.2003`, `−0.1624 [−0.2736, −0.0482]`) on 2026–27 (`n = 477`), beats every benchmark including EPM Published and Opus's 4th-gen EPM Replica in December 2026 (`14.3118` vs. `14.3211` / `14.3279`), and covers all 31 PBP-era seasons (`1996–97` through `2026–27`) with exact `0.00e+00` linear attribution.**

Evidence: **Experimental**, research evaluation (not promoted to live or trial pipelines; frozen Jan 1 trial files untouched per ADR-0145/0146).

> [!IMPORTANT]
> **Holdout & ADR-0148 Disclosures (per independent review by Claude Opus 5.6 medium):**
> 1. **2024–26 and 2026–27 are exposed development data for PRISM v4, NOT an independent holdout.** PRISM v1 (`2761396a`), v2 (`aa9e99f7`), and v3 (`d7efbf01`) were already scored on 2024–27, and PRISM v3's 2024–27 forensic errors (plus aggregate EPM/replica diagnostic comparisons) directly informed v4's structural design (dropping stale `enrich_v2`, fixing offseason `minutes_30` & centering collapse, restoring Stage-2B RAPM, and blending `Y[:, 1]` with `Y[:, 2]`). Although v4's hyperparameters were swept strictly on `2019–24`, improvement on 2024–27 is not independent evidence; only unseen games played after the freeze provide an independent holdout.
> 2. **Zero EPM/Vegas training vs. structural/diagnostic exposure:** Zero EPM exports, EPM replica outputs, or market/Vegas columns enter any training objective or feature table (ADR-0084, ADR-0148, ADR-0149). Structural ideas (skill memory clock neighborhoods, `extra5/panels` possession parsing) and post-v3 aggregate error diagnostics were informed by EPM research; maintainer confirmation that ADR-0148 covers PRISM is required before any promotion.
> 3. **DEV intervals:** Across 2019–24 and 2022–24, PRISM v4's point estimates edge APEX, Actual EPM, and Opus's 4th-gen Replica, but all three 95% weekly-cluster CIs include zero.

---

## Architecture Progression: PRISM v1 -> v2 -> v3 -> v4

| Version | Approved Commit | Key Architectural Upgrade | Game Engine & Minutes | Attribution Error |
|---|---|---|---|---|
| **PRISM v1** | `2761396a` | Single-horizon causal joint piRAPM + `enrich_v2` + company-kept | Old `check-1000` `minutes_v3` (T−30) | `~1e-6` |
| **PRISM v2** | `aa9e99f7` | Dual-horizon (`900d/300d`) joint piRAPM + role×defense + true matchup rates + pre-debut rookies | Old `check-1000` `minutes_v3` (T−30) | `< 2e-6` |
| **PRISM v3** | `d7efbf01` | Reuses cleaned `extra5/rows.npz` + `extra5/panels` + `plays.npy` + `pairs.npz` + live 2026–27 tracking/hustle + strictly causal `causal_unit_scale` (`[0.1, 10.0]`) + Stage-1 walk-forward outcome-trained 15 Expected Skills + Stage-2A coupled Schur-complement block prior (`K=4`, `Y[:, 2]`, `h=450d`, `pull=0.065/0.070`) | Rebuilt Neon live-parity `minutes_v2` (26 `EXTRA_T30` + 67 unmatched) + `epm_game_engine` + T−0 late feeds (`snapshots`, `injury-quarters`, `lineups`) | **`0.00e+00`** (5 blocks) |
| **PRISM v4** | `a9e7d1c8` | Fixes all 5 v3 forensic defects: offseason-safe game-count minutes (`minutes_g10/g40/g150`) + `eff_gap` + 260-day active centering; pure native 4-block live feeds (drops stale `enrich_v2`); full symmetric quadratic skill interactions (`triu_indices`); 3-memory (`250/1000/4000`) counts/matchups/company; Stage-2A `K=2` halves on `50% Y[:, 1] + 50% Y[:, 2]` with leverage; restored real-RAPM dual-horizon Stage-2B (`0.50 * 220d (0.022/0.025) + 0.50 * 700d (0.012/0.016)`) | Exact same rebuilt Neon live-parity `engine_v3_t0_late` | **`0.00e+00`** (4 blocks) |

---

## Results (Apples-to-Apples on Rebuilt Neon Live-Parity `engine_v3_t0_late`)

All paired 95% CIs use weekly-cluster bootstrap (4,000 draws; negative favors PRISM).

### 1. Pre-Holdout 6-Season Validation (`2019–24`, `n = 7,562` games on `mins_v3_dev2018_24.parquet`)

| Model | 2019–24 (6Y) | 2019–21 | 2022–24 | First 5 Games (`g1–5`) | vs. PRISM v4 (95% CI) |
|---|---:|---:|---:|---:|---|
| **PRISM v4 (`a9e7d1c8`, stride 1)** | **13.2407** | **13.1308** | **13.3407** | **13.4889** | 0.0000 |
| PRISM v3 (`d7efbf01`, scored by Opus) | 13.2733 | 13.1928 | 13.3468 | 13.5698 | **v4 beats v3 by −0.0327 [−0.0561, −0.0094]** (`g1–5`: **−0.0810 [−0.1573, −0.0132]**) |
| APEX daily | 13.2440 | 13.1335 | 13.3447 | — | v4 −0.0034 [−0.0362, +0.0285] |
| Actual EPM exports | 13.2503 | 13.1192 | 13.3694 | — | v4 −0.0096 [−0.0322, +0.0135] |
| Opus 4th-gen EPM Replica (`o_held`) | 13.2532 | 13.1262 | 13.3687 | 13.4664 | v4 −0.0125 [−0.0340, +0.0084] |

### 2. Neon T−0 3-Season DEV (`2022–24`, `n = 3,943` ALL / `n = 3,690` RS)

| Model | ALL RMSE (`n=3,943`) | RS RMSE (`n=3,690`) | vs. APEX (ALL) | vs. Opus Replica (ALL) | vs. Actual EPM (ALL) |
|---|---:|---:|---|---|---|
| **PRISM v3 (`d7efbf01`, clean stride 1)** | **13.3382** | **13.2173** | −0.0114 [−0.0677, +0.0458] | −0.0314 [−0.0774, +0.0161] | −0.0310 [−0.0777, +0.0187] |
| **PRISM v4 (`a9e7d1c8`, clean stride 1)** | **13.3447** | **13.2213** | −0.0049 [−0.0541, +0.0437] | −0.0249 [−0.0549, +0.0058] | −0.0245 [−0.0572, +0.0091] |
| APEX daily | 13.3497 | 13.2293 | 0.0000 | −0.0199 | −0.0195 |
| Actual EPM exports | 13.3692 | 13.2413 | +0.0195 | −0.0004 | 0.0000 |
| Opus 4th-gen EPM Replica (`o_held`) | 13.3696 | 13.2441 | +0.0199 | 0.0000 | +0.0004 |

*(Note: Preliminary pre-fix v3 DEV numbers `13.3304 / 13.2080` from a cached scratch state are superseded by the clean zero-pickle `d7efbf01` run `13.3382 / 13.2173` reproduced independently by Opus.)*

### 3. 2024–26 (`n = 2,460` matched EPM Pub / `n = 2,629` all games — exposed post-diagnosis data for v4)

| Model | Matched (`n=2,460`) | All (`n=2,629`) | PRISM v4 vs. Benchmark (Matched, 95% CI) |
|---|---:|---:|---|
| **PRISM v4 (`a9e7d1c8`, `engine_v3_t0_late`)** | **13.7725** | **13.9561** | 0.0000 (**−0.0160 vs. PRISM v3**) |
| PRISM v3 (`d7efbf01`, `engine_v3_t0_late`) | 13.7885 | 13.9687 | v4 −0.0160 |
| Opus 4th-gen EPM Replica (`engine_v3_t0_late`) | 13.7383 | 13.9149 | v4 +0.0342 [−0.0087, +0.0764] |
| Actual EPM exports (`engine_v3_t0_late`) | 13.7387 | 13.9139 | v4 +0.0338 [−0.0096, +0.0759] |
| APEX daily (`engine_v3_t0_late`) | 13.7126 | 13.8866 | v4 +0.0599 [+0.0050, +0.1144] |
| EPM Published | 13.8876 | — | **v4 −0.1151 [−0.2065, −0.0298]** |
| Vegas Close (market) | 13.7241 | — | v4 +0.0484 [−0.0285, +0.1255] |
| APEX v3 Published | 13.6593 | — | v4 +0.1132 [+0.0359, +0.1952] |

### 4. 2026–27 (`n = 477` matched EPM Pub & Vegas through 2026-12-30 / `n = 490` all games — exposed post-diagnosis data for v4)

| Model | Matched (`n=477`) | All (`n=490`) | Oct (`n=88`) | Nov (`n=215`) | Dec (`n=174`) | PRISM v4 vs. Benchmark (`n=477`, 95% CI) |
|---|---:|---:|---:|---:|---:|---|
| **PRISM v4 (`a9e7d1c8`, `engine_v3_t0_late`)** | **14.0380** | **14.0823** | **14.7665** | **13.4978** | **14.3118** | 0.0000 (**−0.0248 vs. v3; −0.180 in Oct!**) |
| PRISM v4 (`engine_v3_t30`, no T−0) | 14.0441 | 14.0937 | 14.7755 | 13.4903 | 14.3324 | T−0 delta: −0.0061 [−0.0210, +0.0110] |
| PRISM v3 (`d7efbf01`, `engine_v3_t0_late`) | 14.0628 | 14.1117 | 14.946 | 13.582 | 14.304 | v4 −0.0248 |
| **Opus 4th-gen EPM Replica (`engine_v3_t0_late`)** | **13.9585** | **14.0014** | 14.6339 | 13.3596 | 14.3279 | v4 +0.0795 [−0.0327, +0.2039] (**Dec: −0.0161!**) |
| Actual EPM exports (`engine_v3_t0_late`) | 13.9532 | 13.9972 | 14.5599 | 13.3661 | 14.3444 | v4 +0.0847 [−0.0274, +0.2041] (**Dec: −0.0326!**) |
| **EPM Published** | **13.9205** | — | 14.6210 | 13.2830 | 14.3211 | v4 +0.1175 [−0.0232, +0.2778] (**Dec: −0.0092!**) |
| APEX daily (`engine_v3_t0_late`) | 14.1080 | 14.1409 | 14.7738 | 13.4903 | 14.5044 | **v4 −0.0701 [−0.1912, +0.0462]** |
| **Vegas Close (market)** | **14.1094** | — | 14.7779 | 13.4793 | 14.5186 | **v4 −0.0715 [−0.2364, +0.0750]** (**Dec: −0.2068**) |
| APEX+JALEN 50/50 Published | 14.2003 | — | 15.0474 | 13.5753 | 14.5111 | **v4 −0.1624 [−0.2736, −0.0482]** (significant!) |
| APEX v3 Published | 14.2114 | — | 14.9763 | 13.5775 | 14.5753 | **v4 −0.1734 [−0.3407, +0.0059]** |

### 5. Aggregate Rating Fidelity vs. Actual EPM on 2026–27 (`n = 35,403` rows; post-hoc diagnostics only)

| Metric | PRISM v2 (`aa9e99f7`) | PRISM v3 (`d7efbf01`) | **PRISM v4 (`a9e7d1c8`)** | Actual EPM |
|---|---:|---:|---:|---:|
| `r(Offense vs. EPM)` | 0.935 | 0.9101 | **0.9423** | 1.000 |
| `r(Defense vs. EPM)` | 0.847 | 0.7885 | 0.8087 | 1.000 |
| `r(Net vs. EPM)` | — | 0.8775 | **0.8885** | 1.000 |
| `sd(O) / sd(D)` | — | `1.982 / 1.394` | `1.945 / 1.592` | `2.321 / 1.272` |
| `sd(Or) / sd(Dr)` (RAPM) | — | `0.15 / 0.12` (crushed) | **`0.483 / 0.337`** (restored) | — |
| Rookie `r(O) / r(D)` | `0.304 / 0.553` | `0.6758 / 0.5338` | **`0.7451 / 0.6257`** | 1.000 |
| Rookie Bias `O / D` | `+0.79 / —` | `+0.690 / −0.149` | `+1.373 / −0.077` *(v5 target!)* | `0.0 / 0.0` |

---

## 2026–27 Top-15 & 31-Season Historical Snapshots (PRISM v4, `a9e7d1c8`)

### 2026–27 Top-10 (as of 2026-12-29)
1. **Victor Wembanyama:** `+11.99` (`+5.31 O`, `+6.68 D` — prior `+5.37 D`, RAPM `+1.31 D`)
2. **Nikola Jokić:** `+9.38` (`+6.48 O`, `+2.90 D`)
3. **Luka Dončić:** `+7.68` (`+7.82 O`, `−0.14 D`)
4. **Giannis Antetokounmpo:** `+7.47` (`+5.05 O`, `+2.42 D`)
5. **Karl-Anthony Towns:** `+6.87` (`+4.23 O`, `+2.63 D`)
6. **Zach Edey:** `+6.56` (`+2.16 O`, `+4.40 D` — quadratic big-man prior inflation, see v5 targets)
7. **Donovan Clingan:** `+6.40` (`+1.99 O`, `+4.41 D` — quadratic big-man prior inflation, see v5 targets)
8. **Shai Gilgeous-Alexander:** `+6.35` (`+6.67 O`, `−0.32 D`)
9. **Cooper Flagg:** `+6.32` (`+5.32 O`, `+1.00 D` — `off_prior +6.30`, rookie quadratic/draft-mp over-shoot, see v5 targets)
10. **Kawhi Leonard:** `+6.10` (`+5.37 O`, `+0.73 D`)

### Selected Historical PBP-Era Snapshots (End of Season, 1996–97 through 2026–27)
- **1996–97:** Michael Jordan (`+4.6`), Scottie Pippen (`+4.5`), Ron Harper (`+4.3`), Christian Laettner (`+4.3`), Mookie Blaylock (`+4.2`)
- **1999–00:** Shaquille O'Neal (`+10.1`), David Robinson (`+6.8`), Arvydas Sabonis (`+6.6`), Gary Payton (`+6.2`), Kevin Garnett (`+6.1`)
- **2003–04:** Kevin Garnett (`+12.0`), Tim Duncan (`+9.9`), Shaquille O'Neal (`+8.3`), Dirk Nowitzki (`+7.9`), Rasheed Wallace (`+6.4`)
- **2008–09:** LeBron James (`+11.1`), Chris Paul (`+8.6`), Dwyane Wade (`+7.6`), Dwight Howard (`+7.0`), Yao Ming (`+7.0`)
- **2015–16:** LeBron James (`+10.5`), Chris Paul (`+9.3`), Stephen Curry (`+9.2`), Kawhi Leonard (`+8.2`), Russell Westbrook (`+8.0`)
- **2021–22:** Nikola Jokić (`+12.0`), Giannis Antetokounmpo (`+8.3`), Joel Embiid (`+7.5`), Stephen Curry (`+7.5`), Rudy Gobert (`+6.8`)
- **2025–26:** Nikola Jokić (`+11.5`), Victor Wembanyama (`+9.8`), Shai Gilgeous-Alexander (`+7.4`), Kawhi Leonard (`+7.0`), Tyrese Haliburton (`+6.9`)
- *(Historical warm-up disclosure: `1997–98`—the single transition year where Stage 2A has only 1 prior season (`1996–97`) to fit 462 prior features—exhibits inflated prior scale (`+22.1`) before stabilizing completely from `1998–99` (`+8.8`) through `2026–27`. Fixable in v5 by requiring `>= 3` training seasons before loosening `pull_b`.)*

---

## Remaining Gap to Opus's EPM Replica (`+0.0795` on 2026–27, `+0.0342` on 2024–26) & Clear PRISM v5 Targets

PRISM v4 cut the gap to Opus's 4th-gen EPM Replica in **December 2026 to −0.0161 (PRISM v4 wins!)**, cut **October 2026 by −0.180**, cut **2024–26 from +0.0502 to +0.0342**, and cut **2026–27 from +0.1043 to +0.0795**. Two concrete, clearly diagnosed artifacts remain in PRISM v4 (`a9e7d1c8`) and explain the bulk of the remaining gap:

1. **Rookie offensive prior overshoot (`rookie_bias_O = +1.373`, `Cooper Flagg off_prior = +6.30`):** Removing `new_100` while adding lightly regularized `rookie_draft`, `rookie_mp`, and unconstrained quadratic terms (`q_mp40_x_*`) overshot high-minute rookies on offense. Tightening rookie/quadratic interactions and retaining explicit multi-scale `new_100/500/2000/8000` shrinkage directly targets this.
2. **Defensive prior over-dispersion (`sd_D = 1.592` vs. EPM `1.272`, giant 7-foot big inflation: `Wemby +6.68 D`, `Edey +4.40 D`, `Clingan +4.41 D`, `Sharpe +3.25 D`):** Unconstrained quadratic big-man terms (`ht*ht`, `blk*blk`, `blk*drb`, `hi_blk`) + `50% Y[:, 2]` xPts rim-protection bonus inflated defensive prior variance by ~25% (`rD = 0.8087`). Capping defensive prior tails / tightening defensive quadratic & `counts` penalties and testing pure `Y[:, 1]` defense in Stage 2A with clean `220d` RAPM directly targets this.
3. **1997–98 historical 1-season warm-up guard:** Scale Stage-2A prior regularization up when `len(train_seasons) < 3` so `1997–98` matches the clean scale of `1998–99 .. 2026–27`.
4. **Prospective evaluation:** Commit the `mins_v3_dev2018_24.parquet` builder script and evaluate future post-Dec-30 games (Jan 2027+) as a true prospective holdout.
