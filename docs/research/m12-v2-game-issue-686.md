# M12 v2 game model: multi-season warm start, context/pace/turnover head, OOF Platt probabilities (#686)

**December 15, 2026 · Original design (lead-frozen) · retrospective replay (development evidence) · no prospective claim**

Module: `src/bil/models/m12_direct_margin_v2.py` (`bil.models.m12_direct_margin_v2`, version
`m12-direct-margin-v2-issue-686-v1`, SHA-256 `7f2e047e8f842b1b5b45a2d62be853e27fa90065fdff16038b1863183fc9e63c` (as of the Core-4 final run).
Tests: `tests/test_m12_direct_margin_v2.py` (17 synthetic tests, data-free). Parent: #667.
This module is additive: the frozen #570 module (`m12_direct_margin.py`) is imported and reused
(slot-sum netdiff, fixture loader, key alignment helpers), never modified. Gold 2023–25 was
previously inspected and Silver 2025–26 is development-exposed, so nothing here is a prospective
claim and no margin result here can establish superior player attribution.

Labels below: **Documented** = pinned artifact/file fact; **Experimental** = measured in this run;
**Original** = the lead-frozen design choice in this module.

## Scheme

- **Ratings source (Original).** Any sha-pinned CSV carrying the v1 `RATING_FIELDNAMES` contract
  (`bil.models.m12_impact`) for one or more seasons. `load_ratings_source` fails closed on a sha
  mismatch, on a fold label mapping to more than one `season_start_year` (or vice versa), and on
  any row whose `residual_fit_through` is on/after its `origin_date`. The season of a game selects
  its fold; examples are built for **all** seasons present in the source, so the head for eval
  season `Y` warm-starts on matured games from every earlier source season. No season/fold is
  hardcoded — the same code path accepts the future Core-4 history+stress ratings (2012–2025)
  without changes, subject to the loader-universe limitation below.
- **Features (home minus away, natural units, known at origin; Original).**
  `netdiff_slots` (minutes-weighted slot sum, identical to #570), `home_ind` (0 at neutral sites),
  `rest_diff_cap3` (per-team `clip(rest_days−1,0,3)` diff, the #561 `extra_rest` transform),
  `b2b_home`, `b2b_away`, `travel_away_log1p_km` (log1p of the away team's last-leg travel,
  miles→km), `tz_shift_away` (away row's ledger `timezone_change_hours`), `altitude_flag`
  (Denver/Salt Lake City venue and not neutral), `pace_dev = pace_rolling − 100`,
  `netdiff_x_pace = netdiff_slots·(pace_rolling−100)/100`, and
  `tov_diff_pace = pace_rolling·(tov_away − tov_home)`. Context is joined from the pinned
  `game-context-v3-release` ledger (forecast fields only; postgame/coach fields excluded;
  **Documented** manifest `a60ea834…48b`, parquet `a64505b7…6423`). Pace is the #553
  `rolling_team` forecast (**Documented** units: per-48 possessions, ≈100 — the same scale as the
  #536 frozen 99.928 team-game pace; it enters only through the centred terms above, never as a
  per-100 rate). Missing context/pace/turnover values take flagged neutral substitutions
  (0 / pace 100 / league prior 0.140) and are counted in the evidence, never dropped silently.
- **Head (Original).** Ridge with unpenalized intercept and predeclared penalties only: **10** on
  `netdiff_slots`, `home_ind`, `netdiff_x_pace` (the #570 block) and **100** on every
  context/pace/turnover column (the #561 block). Weekly Monday checkpoints; a game trains only
  when matured (`known_ord = day+1 < checkpoint`) and only from seasons `≤ eval_season`; below
  30 matured games the labelled possession-form fallback (median-pace slope on netdiff) is used.
  No tuning on any eval fold.
- **Turnover channel (Documented reuse).** #640 `logistic_roles` (binomial logistic, base+role
  features) refit weekly on strictly-earlier games (`weekly_walk_forward`, Monday refits) at the
  published frozen `lam=1000` — not retuned here. In this run: 100/100 weekly fits OK, 0 failure
  weeks, 9,036 team-game rates (**Experimental**). Both-sided-admitted coverage leaves ≈8% of
  built games with a flagged prior-rate substitution on one side (392 home / 410 away of 4,910).
- **Probability (Original).** Arm (a) uses frozen-sigma `Φ(pred/σ)`. Arms (b)/(c) use OOF Platt
  calibration refit at each checkpoint on **earlier-season OOF margins only**:
  `logit P = α + β·margin_hat/σ_cal`, where each earlier-season game's `margin_hat` is the
  walk-forward prediction from the head frozen before its own week. The pool requires ≥200 games
  and both outcomes, else the labelled identity fallback. Log loss, Brier and the in-slice
  reliability slope (diagnostic recalibration slope; never used to recalibrate) are reported.
- **Minutes (Documented reuse).** `pure39` (`team_outcomes.project_minutes`, the #536 parity view)
  is primary for every historical arm. The pluggable `MinutesProvider` interface plus
  `MappingAvailabilityMinutes` implement the availability view (#170/#489-style live records) for
  arm (d); there is no historical availability backfill, so (d) is withheld with `n=0` here and is
  exercised synthetically. Absent availability records withhold the game — they are never
  silently replaced by the parity view.
- **Arms (Original), identical games:** (a) `a_ratings_only` — ratings-only warm-started head;
  (b) `b_context_calibrated` — (a) + rest/B2B/travel/tz/altitude/pace/interaction + Platt;
  (c) `c_tov_calibrated` — (b) + turnover differential; (d) `d_availability` — (c) on availability
  minutes (live/synthetic only, `n=0` historically).
- **Evaluation (Original).** Gold 2023–24/2024–25 and Silver 2025–26 (exposed; decides nothing)
  on identical regular-season keys vs the frozen ten-arm fixture ensemble, `team_daily`, and each
  of the 10 M11 arms; paired Monday-week bootstrap (10,000 draws, seed 535, the #637
  `m12_panels.paired_bootstrap` machinery); one declared Holm family on pooled Gold
  (c vs ten-arm + c vs each of the 11 comparators). Dev folds 2021–22/2022–23 vs
  `prior_only_team`/`b2b_control` run through `m12_panels.build_panel/score_panel` in
  `dev_panel_evaluation` **when the ratings source covers both dev seasons**; with the #548 v1
  ratings it does not (the exploratory 2022–23 fold is warm-start/OOF pool only), so the dev block
  reports `available=False` with that reason and the Gold/Silver table below is the run.

## Inputs (Documented pins, verified fail-closed in-run)

| Input | Value |
| --- | --- |
| #548 ratings CSV | SHA-256 `7cdfb3f46bdbc38cce1037fa72196ba3d3029b5a03c24b8f68b00311dfa06de6` (428,732 rows; folds 2022-exploratory/2023/2024/2025) |
| #553 pace CSV | SHA-256 `d4e8631500acba4b66696c7c86b1483d6b91407f0e824549544ccefc1f4fdd02` (6,150 games, 2021–2025) |
| Game-context ledger | manifest `a60ea834…48b`, parquet `a64505b7…6423` (seasons 2022–2025 read; 4,920 games paired, 0 missing) |
| #536 fixture | `/private/tmp/bil570/reference-v1`, manifest `bc9e053b…520fb3f`; pinned ensemble MSE gaps 0.0 in-run |
| Examples built | 4,910 (2022: 1,230 pool; 2023: 1,230; 2024: 1,225; 2025: 1,225); 10 unflagged-home neutral loader games skipped before any ratings/context join (0 missing ratings origins among flagged games); 1 stale-origin fallback; 6 neutral-site games; 0 pace fallbacks |

Warm start is real in this run (**Experimental**): the first Gold 2023–24 checkpoint trains on
1,230 matured 2022 games with no fallback — contrast #570, whose Gold 2023 opening pool was 0
games (possession-form fallback for the opening weeks).

## Results (Experimental; ΔRMSE = candidate − control, negative favours candidate)

### Margin RMSE on identical keys

| Scope (n) | (a) ratings-only | (b) +context/cal | (c) +TOV | ten-arm | team_daily |
| --- | --- | --- | --- | --- | --- |
| Gold 2023–24 (1,230) | 14.175 | 14.142 | 14.143 | 14.005 | 14.155 |
| Gold 2024–25 (1,225) | 13.998 | 13.922 | 13.904 | 13.863 | 14.027 |
| **Gold pooled (2,455)** | **14.087** | **14.033** | **14.024** | **13.934** | 14.091 |
| Silver 2025–26* (1,225) | 14.630 | 14.596 | 14.567 | 14.414 | 14.544 |

\* Silver is development-exposed and decides nothing. Pinned #570 comparators (published, not
recomputed): `direct_game_trained` 14.093 Gold / 14.617 Silver; ten-arm 13.934 / 14.414
(reproduced exactly in-run). Arm (a) at 14.087 sits essentially on #570's game-trained number —
the differences (2022 warm pool, neutral-site home column) are not a like-for-like improvement
claim.

Pooled-Gold single arms (identical keys): ten-arm 13.934, bpm_bpm2 13.980, xpm 13.990,
openrapm 14.010, epm_v2 14.021, arc 14.031, lebron 14.055, current_pulse 14.056, darko_dpm 14.061,
ei_daily 14.086, team_daily 14.091, pipm_classic 14.360. Arm (c) is point-tied with most single
arms (all week CIs span 0 except pipm_classic, Δ −0.336 [−0.523, −0.167], the one Holm rejection
in the 12-test pooled family).

### Ablation contrasts (paired Monday-week, 10,000 draws, seed 535)

| Contrast | Gold 2023–24 | Gold 2024–25 | Gold pooled | Silver* |
| --- | --- | --- | --- | --- |
| (b) − (a) | −0.033 [−0.099, +0.032] | −0.077 [−0.129, −0.021] | **−0.054 [−0.097, −0.012]** | −0.034 [−0.106, +0.037] |
| (c) − (b) | +0.001 [−0.024, +0.026] | −0.017 [−0.043, +0.009] | −0.008 [−0.026, +0.010] | −0.029 [−0.072, +0.018] |
| (c) − ten-arm | +0.138 [+0.015, +0.259] | +0.041 [−0.038, +0.119] | +0.090 [+0.014, +0.166] | +0.153 [+0.025, +0.274] |

Pooled-Gold Holm (12 tests): only `c − pipm_classic` rejects (adjusted p ≈ 0.000); `c − ten-arm`
adjusted p = 0.213 (unadjusted week p = 0.019) — not Holm-significant.

### Probabilities

| Scope | (a) logloss / Brier / slope | (b) | (c) | ten-arm logloss (published #570) |
| --- | --- | --- | --- | --- |
| Gold pooled | 0.6086 / 0.2109 / 1.187 | 0.6056 / 0.2096 / 1.040 | 0.6055 / 0.2096 / 1.056 | 0.6016 |
| Gold 2023–24 | 0.6122 / 0.2125 / 1.303 | 0.6097 / 0.2111 / 1.241 | 0.6107 / 0.2115 / 1.296 | — |
| Gold 2024–25 | 0.6050 / 0.2093 / 1.103 | 0.6014 / 0.2080 / 0.925 | 0.6004 / 0.2078 / 0.928 | — |
| Silver* | 0.6039 / 0.2080 / 1.161 | 0.6028 / 0.2078 / 0.946 | 0.6013 / 0.2072 / 0.959 | 0.5928 |

Slopes are the in-slice diagnostic (never used to recalibrate). OOF Platt moves the pooled-Gold
slope from 1.187 (a) to ≈1.04–1.06 (b/c), but the 2023–24 fold remains under-confident
(1.24–1.30): calibration fit on the 2022 pool does not fully transfer to 2023–24. Fitted
`β ≈ 1.6` (2023) / `≈2.0` (2024–25) is expected scale compensation for the sigmoid-vs-Φ form
(`Φ(x) ≈ sigmoid(1.7x)`), not evidence about the margins themselves.

### Pool season (not a dev claim)

2022–23 exploratory-fold OOF diagnostics (warm-start pool only): (a) RMSE 12.905, (b) 12.921,
(c) 12.933 — context/TOV blocks do not help in that season, a further reason the pooled-Gold
(b)−(a) gain should not be read as a stable context effect.

## Verdicts

- **Context block (b vs a): supported on pooled Gold, weakly.** ΔRMSE −0.054 with the week CI
  wholly below zero pooled, driven by 2024–25 (−0.077); 2023–24 and Silver intervals span 0 and
  the 2022 pool season is slightly negative. Retain the block at penalty 100 as a small,
  pooled-only gain; do not claim a per-season effect.
- **Turnover channel (c vs b): not supported here.** ΔRMSE −0.008 [−0.026, +0.010] pooled. The
  #640 fixed-pace downstream diagnostic (−0.196 margin RMSE via the #556 count core) does **not**
  transfer to this learned-pace ridge head at penalty 100 in this run; keep the channel behind
  the ablation flag, do not promote it on this evidence.
- **Vs the ten-arm: retain the ten-arm reference.** Arm (c) trails it by +0.090 RMSE pooled
  (week CI [+0.014, +0.166]; Holm-adjusted p = 0.213 in the declared 12-test family), and the
  gap is significant unadjusted in 2023–24 alone. The v2 head closes roughly two-thirds of
  #570's game-trained gap (+0.159 → +0.090 pooled) but does not beat the frozen ensemble on
  margin or probability evidence. Arm (d) remains `n=0` historically by design.

## Core-4 final (#667): v2 ratings run + single-vs-blend decision

> **RELEASED (lead):** corrected #684 ratings at
> `/Volumes/Mini SSD/bil-m12v2-out/684/final-r1/ratings.csv` (SHA-256
> `da75732eb1d274d3a561d9d5a7e77749b391dcda20fe75c6765d8828d67e4153`, same frozen config
> `fed5edd0…0ed3`). Independently verified here: all 1,367,875 rows are string-identical to the
> superseded file outside `uncertainty_*` (every row's uncertainty cols differ; no `kalman_var`
> cols exist in this CSV), and this model reads **no** `uncertainty_*` columns (grep-verified) —
> the r1 numbers below therefore match the quarantined pre-hold run, but they are now produced
> and reported on the corrected pin. Superseded outputs remain quarantined under
> `/Volumes/Mini SSD/bil-m12v2-out/667-final/superseded-8a2b6156/` (do not quote).

*Recorded before any blend Gold numbers were computed (lead pre-declared rule, verbatim substance):*
candidates `S` = best single arm of the v2-ratings run **by the rule already registered in this
module/doc** (do not reselect on Gold); `B50` = fixed 0.5/0.5 average of `S`'s margin and the
ten-arm reference margin (no tuning); `Boof` = blend weight `w` fitted by least squares on
strictly earlier seasons' OOF margins only (per season `Y`, fit `w` on seasons `< Y` with both
forecasts available; clip to [0,1]; if earlier-season ten-arm margins are not available, `Boof`
is "not evaluable"). Decision: choose a blend over `S` only if the blend beats `S` on the **dev
block (2021–2022)** point estimate AND does not raise Silver RMSE; otherwise single. If ten-arm
margins don't exist for dev seasons, the decision defaults to single model (`S`) and Gold blend
numbers are reported as descriptive only. Gold/Silver reported for `S`, `B50`, `Boof` with paired
CIs regardless.

Registered-rule instantiation: the ablation verdicts frozen in this note from the v1-ratings run
(context block retained at penalty 100, pooled-only; turnover channel **not** promoted, Δ null)
make the highest supported rung `S = b_context_calibrated`. This selection was fixed from those
verdicts, not by argmin over the v2-ratings Gold numbers. `Boof` uses
`blend = ten + w·(S − ten)` with `w = clip(Σ(y−ten)(S−ten)/Σ(S−ten)², 0, 1)` fit on earlier
seasons' OOF margins (the scored preds are weekly walk-forward OOF by construction).

Inputs for this final section: Core-4 ratings (corrected r1 file)
`/Volumes/Mini SSD/bil-m12v2-out/684/final-r1/ratings.csv` (SHA-256
`da75732eb1d274d3a561d9d5a7e77749b391dcda20fe75c6765d8828d67e4153`; history folds 2012–2022 —
2021+2022 share the `dev_tuned_ancestry` fold label, handled by the loader's
season→fold-unique / per-origin-season-unique rule — plus stress 2023–2025), frozen core config
`m12-v2-config.json` SHA-256 `fed5edd03a3d18b6fedfa142f83885204983904bee59d9ff1ad7439a565e0ed3`.
Runs: (1) main v2-ratings run (`--extended-universe --refit-pace --dev-panel-pre2021-config`),
(2) control v1-ratings run on the original path, (3) blend analysis from re-scored OOF preds
cross-checked against both evidences, (4) `challenger-verdict.json` per the
`m12_preregistration_v2.validate_challenger_verdict` schema (exactly: `dev_gate_passed`,
`core_config_sha256`, `game_config_sha256`, `ratings_sha256`, `evidence_paths`).

### Results (Experimental; main run on corrected v2 ratings "r1")

Evidence: `667-final/r1/evidence-v2ratings.json` (SHA-256 `5366ba3e…54cb`, 102.8 s, RSS 1.65 GiB,
heavy slot); control: `667-final/r1/control-v1ratings.json` (SHA `1f6412e5…04aa`); analysis:
`667-final/r1/analysis.json` (SHA `a31f5756…1874`, script `667-final/analysis667.py`, re-scored
preds cross-checked vs both evidences at abs diff 0.0). Build: 16,888 examples (2012: 1,229;
2013–2017: 1,230 each; 2025: 1,225), 0 missing context/pace/minutes, 10 unflagged-home skips,
TOV prior-flagged on 3,507 home / 3,528 away team-games (2013+2017 have no canonical #640
source; ≈8% elsewhere). Dev panel ran claim-bearing with the pre-2021-selected config
(half-life 120.0, ridge 4.0 via `select_prior_config` on 2018–2020 targets).

| Scope (n) | (a) | (b) = S | (c) | ten-arm | (b) logloss/Brier/slope |
| --- | --- | --- | --- | --- | --- |
| Gold 2023–24 (1,230) | 14.096 | 14.020 | 14.021 | 14.005 | 0.6025 / 0.2081 / 1.067 |
| Gold 2024–25 (1,225) | 13.929 | 13.849 | 13.842 | 13.863 | 0.5972 / 0.2060 / 0.965 |
| **Gold pooled (2,455)** | **14.013** | **13.935** | **13.932** | **13.934** | **0.5999 / 0.2071 / 1.011** |
| Silver 2025–26* (1,225) | 14.526 | 14.490 | 14.481 | 14.414 | 0.5931 / 0.2031 / 1.026 |

\* Silver development-exposed. Pooled contrasts (week, 10k, seed 535): (b)−(a) −0.078
[−0.119, −0.037]; (c)−(b) −0.003 [−0.009, +0.002] (TOV still null — consistent with keeping
S=(b)); (b)−ten +0.001 [−0.073, +0.074]; (c)−ten −0.003 [−0.077, +0.070]. Holm (12-test pooled
family): (c) rejects vs darko_dpm, ei_daily, pipm_classic, team_daily only.

**Ratings swap isolated (paired v2-ratings minus v1-ratings, identical games, week CIs):**

| Arm | Gold pooled Δ [95%] | Silver Δ [95%] |
| --- | --- | --- |
| (a) | −0.074 [−0.146, −0.006] | −0.104 [−0.182, −0.027] |
| (b) = S | **−0.098 [−0.176, −0.025]** | −0.106 [−0.182, −0.032] |
| (c) | −0.093 [−0.171, −0.020] | −0.087 [−0.163, −0.008] |

Per-fold Gold deltas are all negative point-wise (2023: −0.079/−0.122/−0.122; 2024:
−0.069/−0.073/−0.062) with per-fold CIs touching 0. Interval coverage for S=(b) at nominal
0.50/0.80/0.90/0.95 (checkpoint-σ intervals): Gold pooled 0.484/0.774/0.875/0.925; Silver
0.475/0.759/0.863/0.913 — slightly under-covered at every level (arms a/c near-identical;
full table in `analysis.json`).

**Dev block (2021–2022, pre-2021-selected config; candidates diagnostic tier):** pooled RMSE
S=(b) 13.382 vs `b2b_control` 13.568 and `prior_only_team` 13.627 (2021: 13.980 vs 14.188/14.252;
2022: 12.755 vs 12.918/12.971). Diagnostic contrasts pooled: (b)−b2b −0.186, (b)−prior −0.245.

### Single vs blend (descriptive — decision defaults to single, see below)

| Scope | S=(b) | B50 | Boof (w) | B50−S week Δ [95%] |
| --- | --- | --- | --- | --- |
| Gold 2023–24 | 14.020 | 13.977 | not evaluable | −0.043 [−0.104, +0.016] |
| Gold 2024–25 | 13.849 | 13.816 | 13.817 (w=0.447) | −0.033 [−0.075, +0.011] |
| **Gold pooled** | **13.935** | **13.897** | — (2023 n/a) | **−0.038 [−0.075, −0.001]** |
| Silver* | 14.490 | 14.412 | 14.412 (w=0.498) | −0.078 [−0.143, −0.005] |

Boof evaluable-only pool (2024+2025, per-season w): 14.118 vs S 14.173, Δ −0.055
[−0.097, −0.012]. **Decision: single model S=`b_context_calibrated`.** Ten-arm margins do not
exist for dev seasons 2021–2022 (fixture seasons are 2023–2025 only), so per the pre-declared
rule the blend-vs-S dev test cannot run and the decision defaults to single regardless of the
descriptive Gold/Silver blend gains above. No blend weight was tuned on Gold (B50 fixed;
Boof w's fit strictly earlier seasons).

### Challenger verdict (review r2 fix: literal #570 basis)

Operative file: `667-final/r1-v570/challenger-verdict-r2.json` (SHA-256 `c62470f9…e83f`),
validated with `m12_preregistration_v2.validate_challenger_verdict` (PR #700 worktree):
**valid**, scope `challenger_vs_lean_controls`. Gate basis (literal brief reading):
per-game #570 `direct_game_trained` predictions were **regenerated with the frozen v1 module**
(`bil.models.m12_direct_margin`) on the #548 v1 ratings (`r1-v570/evidence-570.json` SHA
`4c58420d…7144`; per-game preds in `r1-v570/preds570.json`) and first required to reproduce the
pinned aggregates — pooled Gold 14.093 (exact 14.09298) and Silver 14.617 (exact 14.61720) at
published precision ✓. Paired Monday-week (10,000 draws, seed 535) **S minus #570-v1** on
identical games: Gold pooled **Δ −0.158 [−0.254, −0.064]** (2023: −0.172 [−0.344, −0.007];
2024: −0.144 [−0.232, −0.057]); Silver Δ −0.127 [−0.232, −0.032]. Hence
`dev_gate_passed=true` = core (TRUE per #685: m12v2 LF 14256.85 vs v1 14259.13,
v1−m12v2 CI [0.66, 3.73]) AND game (S 13.935 < 14.093 Gold and 14.490 < 14.617 Silver points,
pooled-Gold paired CI vs regenerated #570-v1 excludes 0). Hashes: core config
`fed5edd0…0ed3`, game config `e6c74edc…8b40` (canonical JSON of the frozen game config in
`analysis.json`), ratings (r1) `da75732e…4153`. The earlier `r1/challenger-verdict.json`
(SHA-256 `43038c07…788d`) is superseded on gate-basis grounds (its CI was vs the v1-ratings
control, not #570; see the separate control line above — Δ −0.098 [−0.176, −0.025] for S,
kept as the isolated ratings-swap estimate, **not** the gate basis).

Reproduction (r1 + r2): main CLI as in "Reproduction" plus `--refit-pace --extended-universe
--dev-panel-pre2021-config` on the r1 CSV/SHA; control CLI on the v1 CSV/SHA with `--pace-csv`
(original path); `analysis667.py` (slot); then the frozen #570 CLI
(`python -m bil.models.m12_direct_margin … --output 667-final/r1-v570/evidence-570.json`) and
`r1-v570/paired570.py` (slot) regenerating `paired570.json` + `challenger-verdict-r2.json`.

## Limitations

- **Loader universe.** Default examples come from the pinned darko #536 loader (2018–2025).
  `--extended-universe` switches to the additive BOX_PINS loader (below) for pre-2018 history
  seasons; defaults are unchanged and reproduce this note's numbers exactly.
- The context ledger is a retrospective date proxy; the altitude flag is a Denver/SLC venue
  proxy only (weakly identified, per #561). No causal claim is made for any context column.
- Pace coverage: the cached #553 CSV covers 2021–2025; earlier ratings seasons need
  `--refit-pace` (via `m12_pace.predict_schedule`) or an extended pace CSV.
- Calibration transfers imperfectly across seasons (2023–24 slope 1.24–1.30 after Platt) and the
  ≥200-game earlier-season pool rule means the first scored season in a source is uncalibrated
  by construction (here the 2022 pool season, whose diagnostics are reported separately).
- Turnover rates exist only on both-sided-admitted keys (≈92% coverage); substituted priors are
  flagged per example and counted, but they dilute the (c)−(b) contrast toward zero.
- Retrospective proxies throughout (`observed_date` = played date in the pins); Gold was
  previously inspected and Silver is development-exposed.

## Reproduction

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2
python -m pytest tests/test_m12_direct_margin_v2.py -q
python -m bil.models.m12_direct_margin_v2 \
  --data-root "$ROOT/data" \
  --ratings-csv /private/var/folders/3v/1hxvmw1s3_sdqzk17lv2bmgc0000gn/T/opencode/m12548/ratings.csv \
  --ratings-sha256 7cdfb3f46bdbc38cce1037fa72196ba3d3029b5a03c24b8f68b00311dfa06de6 \
  --pace-csv /private/var/folders/3v/1hxvmw1s3_sdqzk17lv2bmgc0000gn/T/opencode/m12pace553/predictions.csv \
  --reference-fixture /private/tmp/bil570/reference-v1 \
  --output "/Volumes/Mini SSD/bil-m12v2-out/686/evidence.json"
# default --bootstrap-draws 10000, seed 535; output refuses overwrite and must stay outside the repo
```

Reference run (this note): evidence JSON SHA-256
`5c858d7ae15dbf19a544dc5d5817ca3326bf118dfc49599aa4d37620241fecb9` (runtime/memory telemetry
inside is non-byte-reproducible), 14.2 s wall at 2 threads under a heavy-run slot, peak RSS
≈0.98 GiB. The lead reruns the identical CLI on the Core-4 v2 ratings CSV (2012–2025) when
#684 lands; `--ratings-sha256` then pins that file instead.

## Follow-up: Core-4 history universe (2012–2017 examples, extended pace)

Additive extension (same module; default path untouched): `--extended-universe` loads games and
player logs from the pinned `BOX_PINS` snapshots (2003–2025, player/team parquet SHAs verified
fail-closed) via the same `team_games`/`load_appearances` functions the darko loader uses, and
`--refit-pace --extended-universe` refits #553 rolling pace with scheduled games extended to
non-canonical BOX_PINS seasons (2011/2013/2017) over the unchanged canonical history.

**Experimental verification (probe `/Volumes/Mini SSD/bil-m12v2-out/686/probe.json`, heavy slot,
peak RSS 0.72 GiB):**

- Regular-game counts from the pinned boxes: 2012: 1,229 (one game malformed in the snapshot),
  2013–2017: 1,230 each; 2018–2025 match the darko universe exactly. 2017 regular games are
  complete in box data (1,230) even though its possessions are partial.
- **Orientation:** all 10,191 darko-loader games (2018–2025) are present in the extended loader
  with identical `(season, day, home, away, margin, playoff)` — **0 mismatches**. A 2,090
  team-game `project_minutes` sample also matches exactly (max diff 0.0).
- **Pace parity:** extended refit vs the pinned #553 CSV on 2021–2025: 6,150/6,150 games,
  `rolling_team` and `candidate` max abs diff **0.0**. Coverage 2012–2017: 1,229 + 1,230×5
  predictions, 0 fallbacks in the fabricated-ratings example probe (7,379 examples built,
  0 missing context/minutes/pace; 2013/2017 pace uses strictly-earlier canonical history —
  prior-season/league carry per #553, since no admitted possession targets are registered for
  those seasons here). Turnover rates for 2013/2017 remain prior-flagged (no canonical #640
  source; recorded in evidence `seasons_skipped_no_canonical_turnover_source`).
- **Synthetic rule test:** `test_head_for_season_y_uses_only_earlier_seasons_matured_games`
  asserts the first 2022 checkpoint trains on exactly the 140 matured 2020+2021 games and is
  invariant to 2022 outcomes and not-yet-matured games.
- **No regression:** the default-mode rerun (`evidence-v2.json`, SHA-256
  `388a4dc0f43f76a5a0141bdd0fff8122f7b8ada24401cfe80ea7af4f1827c567`) reproduces every number in
  the first evidence exactly (0 diffs across folds/pooled/Silver/pool/dev blocks), and an
  extended-mode smoke run is likewise 0-diff vs the darko smoke. Core-4 rerun command: add
  `--extended-universe` (and `--refit-pace` instead of `--pace-csv` unless an extended pace CSV
  is supplied) to the CLI above.

**Review r1 hardening (N1–N5, no scored-number change):** ledger designated home/away ids are now
stored on `GameContextV2` and cross-checked fail-closed against loader home/away at example build
(the skipped unflagged-home neutral games never reach the join — the documented exception);
loaders fail closed on blank `residual_fit_through`, duplicate `(fold, origin, player)` ratings
rows, and empty `pace_rolling_team` (no silent 100.0), and `--ratings-sha256` is now **required**;
the skip counter is split as `unflagged_home_or_missing_margin_games` (=10) vs
`missing_ratings_origin` (=0 here); and claim-bearing dev runs require an explicit
pre-2021-selected `PanelConfig` source — `--dev-panel-pre2021-config` selects half-life/ridge via
`m12_panels.select_prior_config` (#39 grid on 2018–2020 only, per #637), otherwise the dev block
withholds with `dev_panel_config_not_supplied_pre2021_selection_required` rather than using
synthetic `PanelConfig()` defaults. Post-hardening default rerun (`evidence-v3.json`, SHA-256
`cd4e359293122443e3eb52c11c979f388737a0a072bfa8f0f23fc042aef93461`): scored blocks identical to
`evidence-v2.json` (0 diffs), counters now split 10 unflagged / 0 missing-origin.