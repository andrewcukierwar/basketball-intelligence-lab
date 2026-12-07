# xPM stack, centering and game-forecast layer (M11a.4, #354)

**Status:** Built and tested on synthetic data; one private build, `xpm-stack-v1`. Implements [specification](xpm-methodology.md) §3.5 to §3.9 and §4 under [ADR-0056](../DECISIONS.md#adr-0056--xpm-architectural-reference-and-use-of-published-xpm-values). Parameters and aggregates: [xpm-stack-v1.json](xpm-stack-v1.json). Code: `src/bil/models/xpm/{stack,forecast,stack_data,stack_build,stack_run}.py`. Tests: `tests/test_xpm_stack.py`, `tests/test_xpm_forecast.py`.

**Labels:** Documented, Inferred, Experimental, Original, as in the specification. Nothing was fit, selected or tuned against xPM, EPM, LEBRON or game-line values. No metric was computed on any outcome dated 2023-07-01 or later: every tuning sample is asserted to end before it (`stack_build.season_grams` and `poss_grams` raise otherwise) and the forecast table carries no outcomes. Ratings and forecasts for 2023-24 to 2025-26 were produced from parents fixed before that date and are not scored here (#355 scores them after its freeze).

## Build (private, gitignored)

`data/processed/xpm-stack-v1/`, command `python -m bil.models.xpm.stack_run <data> <out>` (default `--npos box`).

| File | Contents |
| --- | --- |
| `ratings_<arm>.parquet` | Daily as-of oXPM and dXPM in the M11 canonical interchange (`bil.evaluation.m11_ratings.canonical_parquet`: `model_id`, `config_hash`, `clock_type = pregame`, `season`, `as_of_date`, `fit_through = as_of_date - 1`, `player_id`, `o_impact`, `d_impact`, `total_impact`). Arms: `xpm`, `w2-0`, `w2-50`, `raw`, `ctx-base`, `prior-box`, `static`, `stack-poss`. `model_id` is `xpm` for the primary and `xpm-<arm>` otherwise. Seasons 2009-10 to 2025-26. Weekly snapshots through 2022-23, one snapshot every day from the opener to the last regular-season date for 2023-24 onward. |
| `team_game_forecasts.parquet` | One row per regular-season game and arm (162,704 rows): the two teams' core ratings, penalty units, B2B flags, γ, γ′, h, b̂, `t_home`, `t_away`, the primary `signal` and the four registered variants (`signal_overlap_off`, `signal_overlap_cos`, `signal_b2b_refit`, `signal_b2b_off`), and `home_edge_points`. `margin forecast = signal + home_edge_points`, to be mapped through M11's margin head. |
| `parameters.json` | Every fitted parameter (also embedded in the manifest and copied to `docs/research/xpm-stack-v1.json`). |
| `manifest.json` | Input and upstream SHA-256s (`xpm-possessions-v2`, `xpm-rapm-v2`, `xpm-prior-v3`, `xpm-rolling-v2` manifests and key tables, pinned box logs), code SHA-256s, git commit `71db0c9`, parameters, output hashes, runtime and peak RSS. |

Runtime **26.7 s** end to end (data load, six arms of features, all stacks, eight rating files); peak RSS **3.9 GB**; output **92 MB**. The expensive work was #353's R and M60 builds. The 12 GB limit and the 12-hour fallback are not in play.

## What the stack is

- **Components (Inferred form, spec §3.6).** Season-ahead: P and R, with R through the end of *s*−1 (R at the season's first cutoff) and P rows read only when `as_of_day <= d` (`features.prior_as_of`'s rule, applied per game in `Snapshot.lookup`). In-season at cutoff *c*: P, R (latest weekly fit at or before *c*), B90 and M60 exactly at *c*. Per side *k*, xPM_k = Σ_c w_{c,k} C_{c,k}.
- **Centering (spec §3.7).** Each component is shifted per side so its mean over the universe, weighted by this season's possessions before *c*, is 0. Centering is linear, so this is exactly centering oXPM and dXPM after the stack, for any weights, and the tuning sees centered components too (so the −2 replacement is on the same scale as the ratings). On an opening day the weights are last season's possessions, then equal weights. Tested to 1e-9.
- **Tuning target (spec §3.6).** `margin_g = Npos/100 · [h + b·(B2B_home − B2B_away) + Σ w·ΔS] + replacement offset + ε`, with ΔS built from #39 `project_minutes` (mean of a team's last 10 earlier games, previous season at the opener, scaled to 240). Equal game weights; expected-minute weighting enters through the minutes in ΔS. h, b and the nonnegative weights are fitted jointly (Frisch-Waugh: for fixed weights h and b are least squares, so NNLS runs on the partialled-out system, which is the exact joint optimum, checked against a direct NNLS over `[h+, h−, b+, b−, w]` in the tests). b is free in sign.
- **Dated parents.** A parent dated *T* uses target seasons 2006-07 to *T* only, needs at least three, and asserts that no held game falls on or after its origin (the next season's opener, capped at 2023-07-01). Output season *s* uses the parent *min(s−1, 2022)*, so every evaluation season shares the 2022-23 parent. Outputs start in 2009-10; 2004-05 to 2008-09 are burn-in.
- **Samples.** Season-ahead: every regular-season game 2006-07 to 2022-23, including 2011-12, 2013-14 and 2017-18 (box-log margins and minutes), rated by the opener snapshot. In-season: games rated by the latest cutoff at or before their date, for the 14 target seasons with canonical rows (the three without them are excluded).
- **`stack-poss` (Experimental).** The same components, NNLS on unadjusted points per 100 over regular-season possessions, `level + Σ_off Σ_c w_O C_O − Σ_def Σ_c w_D C_D`. In-season rows are the possessions in each week after a cutoff, season-ahead rows the whole following season (2011-12, 2013-14 and 2017-18 have no canonical rows and so no possession sample). The game layer's h and b̂ are least squares on the pre-2023 margins with the possession-tuned signal held at coefficient 1, per parent.
- **RAPM-arm refits.** `w2-0`, `w2-50`, `raw` and `ctx-base` use their own R and M60 and refit both stacks, h, b̂ and γ. `prior-box` uses the box-only P and B90 and refits the same. `static` is `xpm`'s season-ahead stack held all season and refits only γ. None re-selects λ, half-life or α. `gt-weight` and `foul-wide` need RAPM arms #353 did not build and are not built.

## Fitted weights (xpm)

Margin-tuned, unregularized, weights per dated parent. Columns are the O weights then the D weights; h and b̂ are points per 100.

| Parent *T* (output season) | P_O | R_O | B90_O | M60_O | P_D | R_D | B90_D | M60_D | h | b̂ |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2008 (2009-10) | 0.018 | 0.701 | 0.264 | 0.003 | 0.000 | 0.515 | 0.000 | 0.384 | 3.142 | −1.767 |
| 2012 (2013-14) | 0.253 | 0.503 | 0.136 | 0.192 | 0.115 | 0.485 | 0.332 | 0.365 | 2.993 | −1.982 |
| 2018 (2019-20) | 0.283 | 0.521 | 0.133 | 0.199 | 0.313 | 0.545 | 0.000 | 0.314 | 2.829 | −1.812 |
| 2020 (2021-22) | 0.329 | 0.476 | 0.151 | 0.231 | 0.336 | 0.568 | 0.000 | 0.283 | 2.588 | −1.912 |
| 2021 (2022-23) | 0.338 | 0.489 | 0.151 | 0.217 | 0.308 | 0.596 | 0.010 | 0.281 | 2.478 | −2.012 |
| **2022 (2023-24 on)** | 0.351 | 0.482 | 0.170 | 0.202 | 0.187 | 0.607 | 0.101 | 0.263 | 2.464 | −2.046 |

Season-ahead stack (P_O, R_O, P_D, R_D, h, b̂): 2008: 0.299, 0.701, 0.028, 0.628, 3.116, −1.764. 2012: 0.584, 0.467, 0.968, 0.503, 2.966, −1.971. 2018: 0.681, 0.378, 0.745, 0.627, 2.714, −1.823. 2021: 0.748, 0.368, 0.707, 0.654, 2.454, −1.956. **2022: 0.767, 0.373, 0.574, 0.669, 2.443, −1.989.**

The 2022 parents of every arm (in-season; the file has every parent):

| Arm | P_O | R_O | B90_O | M60_O | P_D | R_D | B90_D | M60_D | h | b̂ |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `xpm` | 0.351 | 0.482 | 0.170 | 0.202 | 0.187 | 0.607 | 0.101 | 0.263 | 2.464 | −2.046 |
| `w2-0` | 0.341 | 0.477 | 0.203 | 0.142 | 0.177 | 0.533 | 0.000 | 0.232 | 2.464 | −2.041 |
| `w2-50` | 0.369 | 0.476 | 0.144 | 0.269 | 0.206 | 0.660 | 0.328 | 0.278 | 2.465 | −2.053 |
| `raw` | 0.302 | 0.450 | 0.145 | 0.138 | 0.123 | 0.508 | 0.000 | 0.132 | 2.456 | −2.040 |
| `ctx-base` | 0.347 | 0.484 | 0.175 | 0.199 | 0.189 | 0.592 | 0.099 | 0.276 | 2.465 | −2.047 |
| `prior-box` | 0.313 | 0.500 | 0.209 | 0.170 | 0.278 | 0.596 | 0.140 | 0.260 | 2.466 | −2.047 |
| `stack-poss` | 0.360 | 0.504 | 0.479 | 0.000 | 0.417 | 0.711 | 0.439 | 0.123 | 2.468 | −2.051 |

The weights sum to about 1.2 on offense and 1.16 on defense for `xpm`. The possession-tuned stack leans harder on B90 and not at all on offense M60. (`stack-poss` weights are on per-100 possession points, so they are not on the same scale as the margin weights' ΔS design, but both multiply the same centered components.)

## h and b̂ against −1.70

| | In-season stack | Season-ahead stack | X2 |
| --- | --- | --- | --- |
| b̂, all parents | −1.77 to −2.05 | −1.76 to −1.99 | −1.70 (fit on 2016-26, overlapping the evaluation seasons) |
| b̂, 2022-23 parent | **−2.046** | **−1.989** | |
| h, 2022-23 parent | **2.464** per 100 | **2.443** per 100 | 1.97 per 100 (0.0197, averaged 2021-22 to 2025-26; not used) |

BIL's pre-2023 b̂ is 0.3 to 0.35 points per 100 more negative than X2's coefficient and has the same sign in every parent. `xpm` uses −1.70 in the forecast layer only; `b2b-refit` uses b̂ and `b2b-off` uses 0. None retunes anything.

## Overlap penalty

γ is fitted after the stack with its dated parents, b̂ and h held, on 2009-10 to 2022-23 games rated by the in-season stack (13,208 games; `static`: all 16,658 games).

| Arm | γ (`overlap-load`, constrained) | Unconstrained γ | γ′ (`overlap-cos`) |
| --- | --- | --- | --- |
| `xpm` | **0.000** | −1.51 | 27.37 |
| `w2-0` | 0.000 | −1.49 | 25.76 |
| `w2-50` | 0.000 | −1.75 | 29.28 |
| `raw` | 0.000 | −1.61 | 20.64 |
| `ctx-base` | 0.000 | −1.46 | 27.62 |
| `prior-box` | 0.000 | −1.52 | 27.25 |
| `static` | 0.000 | −4.46 | 40.25 |
| `stack-poss` | 0.000 | −0.78 | 23.52 |

**The primary `overlap-load` penalty fits to γ = 0 in every arm.** The unconstrained estimate is negative: rosters that carry more usage, assist or rebound load than a league-typical team did slightly better than the stack predicted. With γ ≥ 0 the primary therefore equals `overlap-off` on these data. The registered form is kept, since no search over penalty forms is allowed, and the null result is the finding. `overlap-cos` fits a positive γ′ (27.4 per unit of S − S̄, for `xpm`); #355 decides whether it helps out of sample. Both γ and γ′ were fitted on games that include 2021-23, so they carry the development-period label.

## Falsification: direct future-margin tuning against possession tuning

The preregistered check (spec §3.6, #354): any in-season weight moving more than 50% of its 2022-23 value across the last five parents (2018 to 2022), or flipping between zero and nonzero more than once.

- **In-season `xpm` (margin-tuned): unstable.** Two of eight weights moved by more than 50%: `P_D` (up to 80% of its 2022 value) and `B90_D` (a flip from 0.000 to 0.101 across parents; its reference value 0.101 is small, so the relative change is 100%). `w2-50` and `prior-box` trip the same rule (two weights each), `raw` and `ctx-base` trip it with one and two. `w2-0` does not.
- **In-season `stack-poss`: stable.** No weight moved more than 26% (`P_D`), no flips.
- **Season-ahead stacks of both objectives: stable** (largest movement 36% in `prior-box`; 30% in `xpm`).
- **Remedy applied (in-season stacks only, both objectives, every arm).** The ridge penalty toward the 2022-23 parent, strength chosen by forward-chaining inner folds on target seasons 2016-17 to 2022-23. The grid is {0, 0.001, 0.01, 0.1, 1, 10, 100} × tr(G_ww)/p (Original grid). The inner-fold score fell monotonically with strength, so **the grid edge (100) was selected for every arm and both objectives**: the regularized parents are nearly the 2022-23 weights. After the ridge every arm passes the stability rule. The ridge anchors on the 2022-23 parent, which has already seen every fold's test season, so the fold scores favour strong shrinkage by construction; this is the preregistered scheme as written and the strength carries the development-period label. **The ridge changes nothing for the evaluation seasons**: the 2022-23 parent is fit on the same data as its own anchor, so the 2022-23 parent is the plain fit. It changes only the pre-2023 parents (and so γ, γ′, and the pre-2023 ratings). The unregularized and regularized weights are both in `xpm-stack-v1.json` (`plain` and `ridge` per parent), as the specification requires.

Pooled pre-2023 inner folds (the parent dated *t*−1 scored on target season *t*, 2016-17 to 2022-23, unregularized unless noted; margin MSE in points squared per game, possession MSE in points per 100 squared):

| Stack | Margin-tuned margin MSE | Margin-tuned with ridge | Possession-tuned margin MSE | Margin-tuned possession MSE | Possession-tuned possession MSE |
| --- | --- | --- | --- | --- | --- |
| In-season | 175.855 | 175.563 | 175.808 | 13,940.92 | 13,939.13 |
| Season-ahead | 178.204 | n/a | 178.992 | 13,948.24 | 13,947.63 |

Reading: possession tuning is not worse than future-margin tuning on the margin metric in the in-season stack (175.81 against 175.86) and is worse in the season-ahead stack (178.99 against 178.20); on possession MSE it is better in both (by 1.8 and 0.6). All the differences are under 0.5%, so the data do not separate the objectives on pre-2023 folds. The direct margin objective has the less stable weights in the in-season stack, which met the preregistered falsification trigger; the regularized stack gains 0.29 (0.17%) margin MSE on the inner folds. The full comparison against #355's out-of-sample numbers belongs to M11a.5.

## Back-to-back, replacement and forecast arithmetic

- `T_t = Σ_i XPM_i · m_i/48 − γ·Pen_t + b·B2B_t` (points per 100). B2B_t is 1 when the team played any official game (`002`, `004`, `005` or `006`) on the previous calendar day. The game signal is `(pace/100)·(T_home − T_away)` with #39's frozen pace 99.92825203252032 (asserted against the 2021-22 and 2022-23 team logs at build time), and `home_edge_points = pace/100 · h` for the parent.
- Unrated projected minutes (no row readable on the date) are valued at −2 per 100. In tuning this is a known offset moved to the target, so no weight scales it. `stack-poss` gives unrated players 0, as #355's possession predictor does.
- `overlap-load`: `ρ_k = Σ_i (m_i/240) r_ik / μ_k` for usage, assists, offensive and defensive rebounds, `Pen = Σ_k max(0, ρ_k − 1)`. `overlap-cos`: `S_t − S̄` clipped at 0. Exact arithmetic is tested.

## Sensitivity: canonical possession counts

`--npos canonical` uses the canonical rows' count as Npos, which is what the specification text says. A build with it (not kept) gave 2022-23 in-season weights about 17% larger (`R_O` 0.566, `R_D` 0.712), h 2.87, b̂ −2.39, γ′ 33.3 and the same instability verdict. The primary build uses box-log possessions (Original decision 1).

## Original decisions

1. **Npos is the box-log mean possessions for every season** (spec §3.6 says canonical rows). Canonical rows drop mid-possession-substitution possessions and count only 0.85 to 0.86 of the box-log possessions per game, so using them would scale weights by about 1.16 in 14 seasons and by 1 in the three seasons without canonical rows, and would not match the frozen pace the forecast uses (itself a box-log mean). The ratio is recorded in the parameters and the canonical option remains (`--npos canonical`).
2. **Centering is applied to each component** (equivalent to centering oXPM and dXPM, because it is linear). The ratings and the tuning use the centered components.
3. **Unrated means not in the as-of universe.** Season-ahead: no `prior_ahead` row with `as_of_day <= d`. In-season: not in the cutoff's rolling universe. A rated player with no R or M60 row has that component at 0.
4. **Replacement as a tuning offset.** −2 per 100 is applied to unrated projected minutes both in the forecast and, as a known offset, in the margin regression.
5. **Game to cutoff.** A game is rated at the latest cutoff at or before its date (weekly through 2022-23, daily from 2023-24). Games in the three seasons without in-season components (2011-12, 2013-14, 2017-18) are forecast with the season-ahead layer and are marked `ahead-fallback`; they do not enter γ or γ′.
6. **Parent origin** is the next season's opener, capped at 2023-07-01 (the 2019-20 bubble ends after 1 July).
7. **Stability verdict and remedy.** Evaluated on the primary `xpm` in-season stack; the same verdict switches the ridge on for every arm and both objectives; the remedy applies to the in-season stacks only (the rule is stated for in-season weights); strength is chosen per arm and objective on its own inner folds, on the Original grid above. A reference weight of exactly 0 counts any nonzero parent weight as a move (literal reading).
8. **`stack-poss`** has no context or home terms (the spec's level-only form), unrated players contribute 0, and its game layer fixes the signal coefficient at 1 and fits only h and b̂ by least squares.
9. **γ.** One value per arm, fitted on 2009-10 to 2022-23 residuals under each game's dated parent (so a 2009-10 forecast uses a γ fitted through 2022-23, development-period label). The unconstrained value is recorded.
10. **Overlap inputs.** Rates are as of the game's cutoff (weekly, or the game day from 2023-24). A player uses his regular-season window [max(c−90, opener), c) if he has minutes in it, else last regular season. Padding uses S7's constants in possessions toward the league rate of the window (the previous season's when the window holds under 5,000 player-possessions, Original, not tuned). μ_k is the minute-weighted mean of the rates; z is the standardized padded 20-rate vector of §3.4 (minute-weighted mean and sd); S̄ is the mean of S over the season's earlier team-games, or last season's mean when fewer than 60 team-games precede (Original).
11. **Centering weights.** All of the season's possessions (regular and playoff) before the cutoff, offense and defense separately.
12. **Ratings schedule.** Seasons without in-season components get weekly snapshots from the opener to the last regular-season date; `static` uses the in-season schedule.
13. **Games.** 10 regular-season games with no single home team (equal or missing home flags) are skipped. Margins and B2B come from the pinned team logs.
14. **Identifiers.** `config_hash` is the SHA-256 of the arm's fitted-parameter JSON.

## Risks and caveats

- The primary `overlap-load` is a null (γ = 0). #355's `overlap-off` equals `xpm` there, so the `overlap-cos` arm carries the penalty test.
- Pre-2023 parents of the in-season stack are shrunk onto the 2022-23 weights (see above), so pre-2023 ratings are in-sample with respect to the 2022-23 weights. Evaluation seasons are unaffected.
- The inner-fold comparison is pre-2023 only and differences are small; none is a result about 2023 onward.
- Static-attribute caveats of #353 apply to P (birth dates and roster `exp` fields were recorded later).
- Real-data runs are not in CI; the tests cover leakage, dating, arithmetic and the adapter on synthetic data.
