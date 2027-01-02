# PRISM v4 Architecture & Validation Plan (#1067)

## Why PRISM v4 Is Needed (PRISM v3 Forensic Autopsy)

Approved **PRISM v3** (`d7efbf01`, independently reviewed and approved by Claude Opus 5.6 medium) made major structural strides — zero missing minutes (`0.0000`), exact `0.00e+00` 5-block attribution, beating **Vegas Close** (`14.0628` vs `14.1094`, `-0.0466`) and **APEX+JALEN** (`14.2003`, `-0.1375`) on 2026–27 (`n = 477`), beating **EPM Published** on 2024–26 (`13.7885` vs `13.8876`, `-0.0991`), and beating **Opus's 4th-gen EPM Replica** in December 2026 (`14.304` vs `14.412`, `-0.108`).

However, PRISM v3 still trailed **Opus's 4th-gen EPM Replica** on the overall locked windows:
- **2024–26 (`n = 2,460` matched / `2,629` all):** `13.7885` vs `13.7383` (`+0.0502` matched) / `13.9687` vs `13.9149` (`+0.0538` all).
- **2026–27 (`n = 477` matched / `490` all):** `14.0628` vs `13.9585` (`+0.1043` matched) / `14.1117` vs `14.0014` (`+0.1103` all).

A forensic teardown of PRISM v3's saved daily ratings (`prism_v3_ratings_2020_2027.parquet`) exposed **five exact, concrete root causes**:

1. **Opening-season collapse of `minutes_30` and active centering (Oct 2026 Offense `+0.321` gap):**
   - `minutes_30` used calendar-day decay (`2^(-gap/30)`). Over the 185-day offseason, `2^(-185/30) = 0.014` collapsed `mp_sd` from `6.85` (Dec) to `0.98` (Opening Day, `mp_max = 18.8`), erasing starter-vs-bench separation across October (`O_sd = 1.61` on Opening Day, `1.82` in Oct vs `2.23` for Opus Replica).
   - `active_c = (seen > 0) & (gap <= 45)` was all-False on Opening Day, causing `O_center` to jump from `-0.34` to `-2.23`.
2. **Stage 2B accidentally killed RAPM (`Or_sd = 0.15`, `Dr_sd = 0.12`, 99.4% prior):**
   - Choosing `half = 450d, pull = (0.065, 0.070)` on the noisy 3-season `2022–24` DEV window implied `~32,500–35,000` possessions of ridge penalty per player, shrinking RAPM to `< 7%` weight for full-season starters. Stars whose on-court +/- exceeds box stats were systematically under-rated (`Stars diffO = -0.37..-0.45`, `diffD = -0.63..-0.97`), while weak/bench players were over-rated (`Weak diffO = +0.98..+1.13`).
3. **`Y[:, 2]` replaced luck-adjusted defense (`Y[:, 1]`) completely (2024–26 Defense `+0.0923` gap):**
   - Inspection of `apex_upstream/features.py` confirmed `Y[:, 2] = 0.5 * actual + 0.5 * xpts` omits `Y[:, 1]`'s shooter-skill 3PT/FT luck adjustment completely. While `Y[:, 2]` looked better on 2022–24 DEV, PRISM v3's Defense degraded by `+0.0923` on 2024–26 (whereas PRISM v3 Offense + Opus Replica Defense *beat* Opus Replica on 2024–26: `13.8870` vs `13.9149`!).
4. **Stale `enrich_v2` block hurt out-of-sample generalization (`+0.021` on 24–26, `+0.024` on 26–27):**
   - Leave-one-block-out showed `counts` (`-0.050 D / -0.023 O` on 24–26; `-0.046 D / -0.041 O` on 26–27) and `matchups` (`-0.026 D` on 24–26; `-0.045 D` on 26–27) were huge genuine wins, whereas `enrich_v2` helped only 2022–24 DEV (`+0.024`) and hurt both 2024–26 and 2026–27.
5. **Under-powered 3-season DEV selection (`2022–24`, `n = 3,943`) vs. Stage-2A short 40-day blocks:**
   - Selecting `pull`, `Y[:, 2]`, and `enrich_v2` solely on 3 seasons (`±0.055` CI width) overfit 2022–24 quirks. Meanwhile, `K = 4` short 40-day blocks in Stage 2A included collapsed Opening-Day `minutes_30` in 25% of training blocks and weak possession-weighted separation for low-minute / rookie players.

---

## PRISM v4 Design (Strictly Outcome-Trained, Zero EPM Labels, Zero Vegas)

PRISM v4 fixes every one of the 5 defects cleanly inside a unified, strictly causal, interpretable architecture:

1. **Offseason-Safe Playing-Time & Multi-Horizon Minutes Features (Kills Oct Collapse):**
   - Replace calendar-day `minutes_30` / `minutes_400` with **game-count clocks** (`minutes_g10`, `minutes_g40`, `minutes_g150` — exponential decay per *game played*, zero offseason collapse!) PLUS prior-season non-April MPG (`clean_mpg_prior`, zero April garbage-time distortion!).
   - Fix daily active-pool centering to use players with `seen > 0` and `gap <= 260` (always populated on Opening Day, weighted by `minutes_g40`!).
2. **Pure Native Live-Parity Feature Set (Drop Stale `enrich_v2`, Upgrade Multi-Memory Counts & Company-Kept):**
   - Drop `enrich_v2_2027.parquet` completely (`use_enrich_block=False`). Every single feature now comes strictly from `extra5/rows.npz` + `extra5/panels` + `plays.npy` + `pairs.npz` + `hustle.parquet` + `extra5/tracking` (97–100% live 2026–27 parity, exact pre-debut static draft/size `t0..t6` available on Opening Night with zero backdating leak!).
   - Add **4-memory count & company clocks** (`250`, `1000`, `4000`, `16000` possessions, matching Opus's `wide.py` multi-scale representation — with proper hierarchical ridge penalties!) plus `minutes_a_game`, `pace`, `home_share`, and `guarded_by_def` / `guarded_off` / `guarded_star` / `guarded_pts` / `opp_ast` / `opp_tov`!
   - Add explicit **multi-horizon rookie/experience curves** (`new_500`, `new_2000`, `new_8000`, `t7 = is_rookie`, `t8 = is_sophomore`, `t7 * draft`, `t7 * height`, `t7 * age`, `t7 * minutes_g10`) so rookies do NOT lose 72% of their rookie penalty after 5 games (`seen = 250`).
3. **High-SNR Multi-Season Stage-2A Prior + Restored True Stage-2B RAPM (`~220d–320d`, Real `Or/Dr`!):**
   - **Stage 2A (Coupled Multi-Season Prior Fit):** Replace noisy `K = 4` short 40-day blocks (which had collapsed Opening-Day `minutes_30`!) with **multi-season full-season & mid-season causal blocks (`K = 2` halves per season, `H1` strictly pre-season + `H2` strictly pre-midpoint, with `minutes_g10/g40` intact on Day 1!)**, using **luck-adjusted defense `Y[:, 1]`** (ablating pure `Y[:, 1]` vs modest `0.25 * Y[:, 2]` blend strictly on 2018–24!) and **clean Ridge regularization** across the 4 clean blocks (`skills`, `counts`, `matchups`, `company`).
   - **AND TEST DIRECTLY ON 2018–24:** Compare **Two-Horizon Pulled-Prior RAPM** (fast `220d` EPM-clock RAPM with **real RAPM weight** `pull ~ (0.018..0.030)`, `Or_sd ~ 0.65–0.85, Dr_sd ~ 0.50–0.65` + optional slow `600d–900d` anchor blend) AND **Joint Multi-Season Single-Stage Prior (`h = 1200d`)** vs **Stage-2A `K = 2` Coupled Block Prior**!
   - **Bonus nonlinear prior test (if helpful on 2018–24):** Test adding an interpretable **OOF Residual Prior** (or richer 2nd-order skill/minutes/experience curves `curves + all pairwise skill products` under clean group ridge, matching Opus's `wide.curves`!) strictly inside Stage 2A!
4. **High-Power 7-Season Pre-Holdout Validation (`2018–24`, ~8,500 Games + 10-Season `2015–24` OOS Possession Prediction — ZERO 2025–27 Peeking!):**
   - Select ALL PRISM v4 architectural & hyperparameter choices strictly on **pre-holdout `2018–24`** (all 7 seasons `<= 2024`, > 2.1x the sample size of 2022–24 DEV, ZERO 2025–27 data!), checking BOTH:
     1. **Primary criterion:** 7-season `2018–24` walk-forward game-margin RMSE (`n ~ 8,600` games on `minutes_v3` / `epm_game_engine`, plus sub-breakdown on `2018–21`, `2022–24`, and **Opening-Month Oct/Nov early-season RMSE** so we explicitly measure early-season sharpness!), AND
     2. **Secondary criterion:** 10-season `2015–24` out-of-sample possession prediction MSE (how accurately strictly pre-game `(off, def)` predicts actual next-day possession points `Y[:, 0]`, > 2.5M possessions!).
5. **Independent Review Gate (Claude Opus 5.6 medium):**
   - Commit frozen PRISM v4, run all unit/causality/attribution/no-duplicate tests + `ruff` + `mypy`, and obtain a fresh **`approve` verdict from Claude Opus 5.6 medium** on the exact committed SHA BEFORE scoring 2024–26 and 2026–27!

---

## Success Criteria for PRISM v4
- **Pre-holdout `2018–24` (`n ~ 8,600` games) & `2022–24`:** Beat PRISM v3 (`13.3382`) cleanly on `2018–24` AND improve Opening-Month (Oct) early-season accuracy while maintaining real RAPM spread (`Or_sd ~ 0.5–0.9`, `Dr_sd ~ 0.4–0.7`) and realistic O/D spread (`O_sd ~ 2.1–2.3`, `D_sd ~ 1.15–1.30`).
- **Locked `2024–26` & `2026–27` (disclosed as repeat looks after v1–v3, scored ONLY after Opus `approve`):** Close the gap to (or beat!) **Opus's 4th-gen EPM Replica** (`13.7383` on 2024–26 `n = 2,460`, `13.9585` on 2026–27 `n = 477`), while staying 100% free of EPM labels/features and Vegas data, interpretable (exact 4-block attribution), and unified across all 31 PBP-era seasons (`1996–97` through `2026–27`).
