# xPM stack, centering and game-forecast layer (M11a.4, #354)

**Status:** Built and tested on synthetic data. The current build is `xpm-stack-v5` (#462, not frozen; see [v5](#v5-462-recursive-ridge-and-fallback)). `xpm-stack-v4` (#428) is the build frozen as `xpm-freeze-v2` (see [v4](#v4-428-the-v2-freeze-build)). `xpm-stack-v3` applied the #426 fixes to v2's inputs (see [#426 revision](#426-revision-xpm-stack-v3)). Before it came `xpm-stack-v2` (v1 is superseded: its pre-2023 snapshots were weekly, so the M11 loader could not read 2021-22 and 2022-23). Implements [specification](xpm-methodology.md) §3.5 to §3.9 and §4 under [ADR-0056](../DECISIONS.md#adr-0056--xpm-architectural-reference-and-use-of-published-xpm-values). Parameters and aggregates: [xpm-stack-v5.json](xpm-stack-v5.json), [xpm-stack-v4.json](xpm-stack-v4.json), [xpm-stack-v3.json](xpm-stack-v3.json) and [xpm-stack-v2.json](xpm-stack-v2.json) (the superseded v1 parameter file was removed). Code: `src/bil/models/xpm/{stack,forecast,stack_data,stack_build,stack_run}.py`. Tests: `tests/test_xpm_stack.py`, `tests/test_xpm_forecast.py`.

**Labels:** Documented, Inferred, Experimental, Original, as in the specification. Nothing was fit, selected or tuned against xPM, EPM, LEBRON or game-line values. No metric was computed on any outcome dated 2023-07-01 or later: every tuning sample is asserted to end before it (`stack_build.season_grams` and `poss_grams` raise otherwise) and the forecast table carries no outcomes. Ratings and forecasts for 2023-24 to 2025-26 were produced from parents fixed before that date and are not scored here (#355 scores them after its freeze).

## Build (private, gitignored)

`data/processed/xpm-stack-v2/`, command `python -m bil.models.xpm.stack_run <data> <out>` (default `--npos box`).

| File | Contents |
| --- | --- |
| `ratings_<arm>.parquet` | Daily as-of oXPM and dXPM in the M11 canonical interchange (`bil.evaluation.m11_ratings.canonical_parquet`: `model_id`, `config_hash`, `clock_type = pregame`, `season`, `as_of_date`, `fit_through = as_of_date - 1`, `player_id`, `o_impact`, `d_impact`, `total_impact`). Arms: `xpm`, `w2-0`, `w2-50`, `raw`, `ctx-base`, `prior-box`, `static`, `stack-poss`. `model_id` is `xpm` for the primary and `xpm-<arm>` otherwise. Seasons 2009-10 to 2025-26, **one snapshot per calendar day** from the opener to the last regular-season date in every season (about 1.78 million rows per arm), so M11's `checked_snapshot` finds a pregame snapshot for every game day, including 2021-22 and 2022-23. In-season arms carry the latest cutoff snapshot at or before the day forward (as-of safe). Season-ahead ratings are re-centered at the day. See Original decisions 15 and 16. |
| `team_game_forecasts.parquet` | One row per regular-season game and arm (162,704 rows): the two teams' core ratings, penalty units, B2B flags, γ, γ′, h, b̂, `t_home`, `t_away`, the primary `signal` and the four registered variants (`signal_overlap_off`, `signal_overlap_cos`, `signal_b2b_refit`, `signal_b2b_off`), and `home_edge_points`. `margin forecast = signal + home_edge_points`, to be mapped through M11's margin head. |
| `parameters.json` | Every fitted parameter (also embedded in the manifest and copied to `docs/research/xpm-stack-v2.json`). |
| `manifest.json` | Input and upstream SHA-256s (`xpm-possessions-v2`, `xpm-rapm-v2`, `xpm-prior-v3`, `xpm-rolling-v2` manifests and key tables, pinned box logs), code SHA-256s, git commit `d25744d` (clean tree; the manifest records `tree_dirty`), parameters, output hashes, runtime and peak RSS. |

Runtime **45.3 s** end to end (data load, six arms of features, all stacks, eight daily rating files); peak RSS **3.8 GB**; output **158 MB**. The expensive work was #353's R and M60 builds. The 12 GB limit and the 12-hour fallback are not in play.

## What the stack is

- **Components (Inferred form, spec §3.6).** Season-ahead: P and R, with R through the end of *s*−1 (R at the season's first cutoff) and P rows read only when `as_of_day <= d` (`features.prior_as_of`'s rule, applied per game in `Snapshot.lookup`). In-season at cutoff *c*: P, R (latest weekly fit at or before *c*), B90 and M60 exactly at *c*. Per side *k*, xPM_k = Σ_c w_{c,k} C_{c,k}.
- **Centering (spec §3.7).** Each component is shifted per side so its mean over the universe, weighted by this season's possessions before *c*, is 0. Centering is linear, so this is exactly centering oXPM and dXPM after the stack, for any weights, and the tuning sees centered components too (so the −2 replacement is on the same scale as the ratings). On an opening day the weights are last season's possessions, then equal weights. Tested to 1e-9.
- **Tuning target (spec §3.6).** `margin_g = Npos/100 · [h + b·(B2B_home − B2B_away) + Σ w·ΔS] + replacement offset + ε`, with ΔS built from #39 `project_minutes` (mean of a team's last 10 earlier games, previous season at the opener, scaled to 240). Equal game weights; expected-minute weighting enters through the minutes in ΔS. h, b and the nonnegative weights are fitted jointly (Frisch-Waugh: for fixed weights h and b are least squares, so NNLS runs on the partialled-out system, which is the exact joint optimum, checked against a direct NNLS over `[h+, h−, b+, b−, w]` in the tests). b is free in sign.
- **Dated parents.** A parent dated *T* uses target seasons 2006-07 to *T* only, needs at least three, and asserts that no held game falls on or after its origin (the next season's opener, capped at 2023-07-01). Output season *s* uses the parent *min(s−1, 2022)*, so every evaluation season shares the 2022-23 parent. Outputs start in 2009-10; 2004-05 to 2008-09 are burn-in.
- **Samples.** Season-ahead: every regular-season game 2006-07 to 2022-23, including 2011-12, 2013-14 and 2017-18 (box-log margins and minutes), rated by the opener snapshot. In-season: games rated by the latest cutoff at or before their date, for the 14 target seasons with canonical rows (the three without them are excluded).
- **`stack-poss` (Experimental).** The same components, NNLS on unadjusted points per 100 over regular-season possessions, `level + Σ_off Σ_c w_O C_O − Σ_def Σ_c w_D C_D`. In-season rows are the possessions in each week after a cutoff, season-ahead rows the whole following season (2011-12, 2013-14 and 2017-18 have no canonical rows and so no possession sample). The game layer's h and b̂ are least squares on the pre-2023 margins with the possession-tuned signal held at coefficient 1, per parent.
- **RAPM-arm refits.** `w2-0`, `w2-50`, `raw` and `ctx-base` use their own R and M60 and refit both stacks, h, b̂ and γ. `prior-box` uses the box-only P and B90 and refits the same. `static` is `xpm`'s season-ahead stack held all season and refits only γ. None re-selects λ, half-life or α. `gt-weight` and `foul-wide` need RAPM arms #353 did not build and are not built in v2 or v3. `xpm-stack-v4` runs them as fixed-weight substitutions (see [v4](#v4-428-the-v2-freeze-build)).

## Fitted weights (xpm)

Margin-tuned, unregularized, weights per dated parent. Columns are the O weights then the D weights; h and b̂ are points per 100.

| Parent *T* (output season) | P_O | R_O | B90_O | M60_O | P_D | R_D | B90_D | M60_D | h | b̂ |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2008 (2009-10) | 0.018 | 0.701 | 0.264 | 0.003 | 0.000 | 0.515 | 0.000 | 0.384 | 3.142 | −1.767 |
| 2012 (2013-14) | 0.253 | 0.504 | 0.136 | 0.192 | 0.116 | 0.485 | 0.332 | 0.365 | 2.994 | −1.982 |
| 2018 (2019-20) | 0.284 | 0.521 | 0.132 | 0.199 | 0.313 | 0.545 | 0.000 | 0.314 | 2.830 | −1.812 |
| 2020 (2021-22) | 0.330 | 0.476 | 0.151 | 0.231 | 0.337 | 0.568 | 0.000 | 0.283 | 2.589 | −1.912 |
| 2021 (2022-23) | 0.338 | 0.489 | 0.151 | 0.217 | 0.309 | 0.596 | 0.010 | 0.281 | 2.479 | −2.012 |
| **2022 (2023-24 on)** | 0.352 | 0.482 | 0.170 | 0.202 | 0.188 | 0.607 | 0.100 | 0.263 | 2.465 | −2.046 |

Season-ahead stack (P_O, R_O, P_D, R_D, h, b̂): 2008: 0.299, 0.701, 0.028, 0.628, 3.116, −1.764. 2012: 0.584, 0.467, 0.968, 0.503, 2.966, −1.971. 2018: 0.681, 0.378, 0.745, 0.627, 2.714, −1.823. 2021: 0.748, 0.368, 0.707, 0.654, 2.454, −1.956. **2022: 0.767, 0.373, 0.574, 0.669, 2.443, −1.989.**

The 2022 parents of every arm (in-season; the file has every parent):

| Arm | P_O | R_O | B90_O | M60_O | P_D | R_D | B90_D | M60_D | h | b̂ |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `xpm` | 0.352 | 0.482 | 0.170 | 0.202 | 0.188 | 0.607 | 0.100 | 0.263 | 2.465 | −2.046 |
| `w2-0` | 0.341 | 0.477 | 0.202 | 0.142 | 0.177 | 0.533 | 0.000 | 0.232 | 2.465 | −2.041 |
| `w2-50` | 0.369 | 0.476 | 0.143 | 0.269 | 0.207 | 0.660 | 0.328 | 0.278 | 2.465 | −2.052 |
| `raw` | 0.302 | 0.450 | 0.145 | 0.138 | 0.124 | 0.508 | 0.000 | 0.132 | 2.457 | −2.040 |
| `ctx-base` | 0.347 | 0.484 | 0.175 | 0.199 | 0.190 | 0.592 | 0.099 | 0.275 | 2.465 | −2.047 |
| `prior-box` | 0.314 | 0.500 | 0.209 | 0.170 | 0.278 | 0.596 | 0.139 | 0.260 | 2.466 | −2.047 |
| `stack-poss` | 0.382 | 0.503 | 0.464 | 0.000 | 0.407 | 0.710 | 0.447 | 0.123 | 2.468 | −2.050 |

The table was empty in the version of this report merged with #354. The rows above (added under #426) are `xpm-stack-v2`'s unregularized 2022 parents. In v2 the ridge 2022 parent equals the unregularized one. `static` reuses `xpm`'s season-ahead parents. The weights sum to about 1.2 on offense and 1.16 on defense for `xpm`. The possession-tuned stack leans harder on B90 and not at all on offense M60. The `stack-poss` h and b̂ are its game-layer least-squares values.

## h and b̂ against −1.70

| | In-season stack | Season-ahead stack | X2 |
| --- | --- | --- | --- |
| b̂, all parents | −1.77 to −2.05 | −1.76 to −1.99 | −1.70 (fit on 2016-26, overlapping the evaluation seasons) |
| b̂, 2022-23 parent | **−2.046** | **−1.989** | |
| h, 2022-23 parent | **2.465** per 100 | **2.443** per 100 | 1.97 per 100 (0.0197, averaged 2021-22 to 2025-26; not used) |

BIL's pre-2023 b̂ is 0.3 to 0.35 points per 100 more negative than X2's coefficient and has the same sign in every parent. `xpm` uses −1.70 in the forecast layer only; `b2b-refit` uses b̂ and `b2b-off` uses 0. None retunes anything.

## Overlap penalty

γ is fitted after the stack with its dated parents, b̂ and h held, on 2009-10 to 2022-23 games rated by the in-season stack (13,208 games; `static`: all 16,658 games).

| Arm | γ (`overlap-load`) | Unconstrained γ | γ′ (`overlap-cos`) | γ, plain parents | Unconstrained γ, plain | γ′, plain parents |
| --- | --- | --- | --- | --- | --- | --- |
| `xpm` | 0.000 | −1.51 | 27.44 | 0.000 | −1.90 | 29.34 |
| `w2-0` | 0.000 | −1.49 | 25.82 | 0.000 | −1.95 | 27.23 |
| `w2-50` | 0.000 | −1.75 | 29.34 | 0.000 | −2.06 | 31.46 |
| `raw` | 0.000 | −1.61 | 20.70 | 0.000 | −1.92 | 21.06 |
| `ctx-base` | 0.000 | −1.46 | 27.68 | 0.000 | −1.85 | 29.57 |
| `prior-box` | 0.000 | −1.52 | 27.32 | 0.000 | −1.97 | 29.26 |
| `static` | 0.000 | −4.46 | 40.25 | 0.000 | −4.46 | 40.25 |
| `stack-poss` | 0.000 | −0.78 | 23.32 | 0.000 | −0.98 | 24.83 |

"Plain parents" are the unregularized parents (before the ridge remedy), recorded so #355 can report both. The ridge changes γ′ by about 2 per unit (for `xpm` 27.4 with the ridge, 29.3 without) and so changes 2023+ `overlap-cos` signals; γ is zero either way.

**The primary `overlap-load` penalty fits to γ = 0 in every arm.** The unconstrained estimate is negative: rosters that carry more usage, assist or rebound load than a league-typical team did slightly better than the stack predicted. With γ ≥ 0 the primary therefore equals `overlap-off` on these data. The registered form is kept, since no search over penalty forms is allowed, and the null result is the finding. `overlap-cos` fits a positive γ′ (27.4 per unit of S − S̄ for `xpm`, 29.3 on the plain parents); #355 decides whether it helps out of sample. Both γ and γ′ were fitted on games that include 2021-23, so they carry the development-period label.

## Falsification: direct future-margin tuning against possession tuning

The preregistered check (spec §3.6, #354): any in-season weight moving more than 50% of its 2022-23 value across the last five parents (2018 to 2022), or flipping between zero and nonzero more than once.

- **In-season `xpm` (margin-tuned): unstable.** Two of eight weights moved by more than 50%: `P_D` (up to 79% of its 2022 value) and `B90_D` (a flip from 0.000 to 0.100 across parents; its reference value is small, so the relative change is 100%). `w2-50` and `prior-box` trip the same rule (two weights each), `raw` and `ctx-base` trip it with one and two. `w2-0` does not.
- **In-season `stack-poss`: stable.** No weight moved more than 27% (`P_D`), no flips.
- **Season-ahead stacks of both objectives: stable** (largest movement 36% in `prior-box`; 30% in `xpm`).
- **Remedy applied (in-season stacks only, both objectives, every arm).** The ridge penalty toward the 2022-23 parent, strength chosen by forward-chaining inner folds on target seasons 2016-17 to 2022-23. The grid is {0, 0.001, 0.01, 0.1, 1, 10, 100} × tr(G_ww)/p (Original grid). The inner-fold score fell monotonically with strength, so **the grid edge (100) was selected for every arm and both objectives**: the regularized parents are nearly the 2022-23 weights. After the ridge every arm passes the stability rule. The ridge anchors on the 2022-23 parent, which has already seen every fold's test season, so the fold scores favour strong shrinkage by construction; this is the preregistered scheme as written and the strength carries the development-period label. **The ridge leaves the 2022-23 parent's weights, h and b̂ unchanged**: that parent is fit on the same data as its own anchor, so it is the plain fit (tested). The ridge does change the pre-2023 parents, and through them the pre-2023 signals that #355's native head is fit on, and γ′ (so the 2023+ `overlap-cos` signals); γ is zero either way. The unregularized and regularized weights are both in `xpm-stack-v2.json` (`plain` and `ridge` per parent), as the specification requires.

Pooled pre-2023 inner folds (the parent dated *t*−1 scored on target season *t*, 2016-17 to 2022-23, unregularized unless noted; margin MSE in points squared per game, possession MSE in points per 100 squared):

| Stack | Margin-tuned margin MSE | Margin-tuned with ridge | Possession-tuned margin MSE | Margin-tuned possession MSE | Possession-tuned possession MSE |
| --- | --- | --- | --- | --- | --- |
| In-season | 175.852 | 175.560 | 175.790 (ridge parents; see below) | 13,940.83 | 13,939.02 |
| Season-ahead | 178.204 | n/a | 178.478 | 13,944.40 | 13,943.81 |

**Correction (#426).** The in-season "possession-tuned margin MSE" of 175.790 was computed with the **ridge-regularized** possession parents, not the unregularized ones the table header states. The margin-tuned columns were unregularized as stated. With unregularized possession parents the value is 175.813 (`xpm-stack-v3`, whose stack Grams are identical to v2's). The conclusion below is unchanged. See [#426 revision](#426-revision-xpm-stack-v3).

Reading: possession tuning is not worse than future-margin tuning on the margin metric in the in-season stack (175.79 against 175.85) and is worse in the season-ahead stack (178.48 against 178.20); on possession MSE it is better in both (by 1.8 and 0.6). All the differences are under 0.5%, so the data do not separate the objectives on pre-2023 folds. The direct margin objective has the less stable weights in the in-season stack, which met the preregistered falsification trigger; the regularized stack gains 0.29 (0.17%) margin MSE on the inner folds. The full comparison against #355's out-of-sample numbers belongs to M11a.5.

## #426 revision (`xpm-stack-v3`)

`xpm-stack-v3` uses code commit `b70ecf3` and the **same upstream inputs as v2** (`xpm-possessions-v2`, `xpm-rapm-v2`, `xpm-prior-v3`, `xpm-rolling-v2`), so only the #426 fixes differ. #428 rebuilds the stack on the #425 and #427 inputs. Every number here is fit on games before 2023-07-01. These fixes came after `xpm-freeze-v1` was scored (ADR-0061).

**Fixes.**

1. **`RateBook.at` weights.** Once the 90-day window is live (at least 5,000 player-possessions), the league mean μ_k and the standardization of the role vectors are weighted by window minutes only. Previously, players with no window minutes carried their full previous-season minutes: 39.6% of the weight on 2021-11-15. These players keep their own previous-season rates, but they no longer weight the league reference. Spec §3.8 amended.
2. **Causal stability anchor.** The ridge parent dated *t* is shrunk toward the unregularized parent dated *t*−1 (`stack.lagged_anchors`), not toward the 2022-23 parent. Inner fold *t* fits parent *t*−1, which is anchored on parent *t*−2. No fold's anchor has seen its test season, and no 2021-23 signal comes from a parent shrunk toward weights fit on those games. The first parent has no anchor and stays unregularized. Spec §3.6 amended.
3. **Inner-fold report.** "Possession-tuned margin MSE" now uses the unregularized possession parents. The ridge parents are reported separately as `margin_mse_poss_ridge` when a ridge is selected.

**Ridge strength and stability.** With the causal anchor, the inner-fold score is no longer monotone in κ. The selected strength is interior for most arms. After the ridge, **no in-season arm passes the stability rule.** For `xpm`, the only failing weight is `B90_D`: its 2022 ridge value is 0.011, and it flips between zero and nonzero twice across 2018 to 2022. The v2 "pass after ridge" came from pulling every parent onto the 2022 weights. The rule and grid are preregistered, so nothing was retuned. #428 reports both the unregularized and regularized weights, as §7 requires.

| Margin stack (in-season) | Score at κ = 0 | Best score | κ |
| --- | --- | --- | --- |
| v2 (2022 anchor) | 175.852 | 175.560 | 100 (grid edge) |
| v3 (lagged anchor) | 175.852 | 175.842 | 1 |

`stack-poss` selects κ = 0 in v3: its possession-MSE score rises with any shrinkage.

**2022 ridge parents (v3).** These now differ from the unregularized 2022 parents, because the anchor is the 2021 parent. For `xpm`, the regularized weights are 0.342, 0.486, 0.156 and 0.214 on offense and 0.303, 0.594, 0.011 and 0.277 on defense; h is 2.465 and b̂ is −2.045. The 2023+ ratings of every ridge arm change accordingly.

**Overlap penalties** (pre-2023 games, unchanged samples):

| Arm | κ v2 → v3 | Stable after ridge (v3) | γ v2 → v3 | Unconstrained γ v2 → v3 | γ′ v2 → v3 | γ′ plain v2 → v3 |
| --- | --- | --- | --- | --- | --- | --- |
| `ctx-base` | 100.0 → 1.0 | no | 0.000 → 0.000 | -1.46 → -1.84 | 27.68 → 34.23 | 29.57 → 34.35 |
| `prior-box` | 100.0 → 1.0 | no | 0.000 → 0.000 | -1.52 → -1.98 | 27.32 → 32.91 | 29.26 → 33.02 |
| `raw` | 100.0 → 100.0 | no | 0.000 → 0.000 | -1.61 → -1.94 | 20.70 → 22.05 | 21.06 → 21.82 |
| `stack-poss` | 100.0 → 0.0 | n/a (no ridge) | 0.000 → 0.000 | -0.78 → -1.01 | 23.32 → 21.38 | 24.83 → 21.38 |
| `static` | n/a | n/a (no ridge) | 0.000 → 0.000 | -4.46 → -4.33 | 40.25 → 56.15 | 40.25 → 56.15 |
| `w2-0` | 100.0 → 1.0 | no | 0.000 → 0.000 | -1.49 → -1.98 | 25.82 → 31.31 | 27.23 → 31.38 |
| `w2-50` | 100.0 → 10.0 | no | 0.000 → 0.000 | -1.75 → -2.04 | 29.34 → 36.64 | 31.46 → 36.51 |
| `xpm` | 100.0 → 1.0 | no | 0.000 → 0.000 | -1.51 → -1.90 | 27.44 → 33.87 | 29.34 → 33.97 |

- **`overlap-load` remains null.** γ = 0 in every arm, and the unconstrained estimate becomes more negative (−1.51 → −1.90 for `xpm`). Correcting the league reference does not rescue the registered load penalty. #428 reports this as a negative mechanism result.
- **`overlap-cos` γ′ rises** by about 20% in most arms (`xpm` 27.4 → 33.9) and by 40% in `static`, but only 6.5% in `raw`, and it falls in `stack-poss` (23.3 → 21.4). Previously, the depressed and mixed-weight standardization shrank S − S̄. v1 (#355) already found `overlap-cos` better in Silver. #428 rescores it under `xpm-freeze-v2`, and its 2023+ results carry the previously-inspected labels of [ADR-0061](../DECISIONS.md#adr-0061--xpm-v2-amendments-after-v1-scoring-425-426-427).

**Inner folds (v3, pooled 2016-17 to 2022-23):**

| Stack | Margin-tuned margin MSE | Margin-tuned with ridge | Possession-tuned margin MSE (plain) | Margin-tuned possession MSE | Possession-tuned possession MSE |
| --- | --- | --- | --- | --- | --- |
| In-season | 175.852 | 175.842 | 175.813 | 13,940.83 | 13,939.02 |
| Season-ahead | 178.204 | n/a | 178.478 | 13,944.40 | 13,943.81 |

The objectives still cannot be separated. In-season, the margin difference is 0.02% and the possession difference about 0.004%. Season-ahead, margin tuning is ahead by 0.15%. The causal ridge gains 0.010 margin MSE, against the 0.29 that v2's non-causal anchor appeared to gain.

## v4 (#428): the v2 freeze build

`xpm-stack-v4`, code commit `9b1bcff`, built with the command below. It took 65 s, with a peak RSS of 3.7 GB; aggregates are in [xpm-stack-v4.json](xpm-stack-v4.json).

```
python -m bil.models.xpm.stack_run <data> <out> --possessions xpm-possessions-v3 --rapm xpm-rapm-v3 \
  --prior xpm-prior-v4 --rolling xpm-rolling-v4 --substitutions gt-weight,foul-wide
```

It combines the #425 prior and rolling fixes, the #427 targets and the #426 stack rules. Every fit uses games before 2023-07-01.

- **Snapshots.** There are 887 in-season snapshots (v3: 872), because the 2023+ daily schedule now runs to the last regular-season date. Each arm has 2,608,542 rating rows, against 1,782,497 in v3, because the #425 universe also keeps players who are inactive but within the horizon (see spec §7.2).
- **Stability ridge** (lagged anchor). κ is 10 for `xpm`, `w2-50` and `ctx-base`; 1 for `w2-0` and `prior-box`; 100 for `raw`; and 0 for `stack-poss`. The stability rule still triggers after the ridge. The `xpm` 2022 ridge parent's weights are 0.335, 0.495, 0.160 and 0.205 on offense and 0.247, 0.600, 0.021 and 0.278 on defense; h is 2.465 and b̂ is −2.045.
- **Overlap.** γ = 0 in every arm, with unconstrained estimates from −0.97 (`stack-poss`) to −4.30 (`static`); for `xpm` it is −1.94. γ′ is 33.93 for `xpm`, with a range of 21.20 (`stack-poss`) to 56.16 (`static`).
- **Inner folds** (in-season, pooled):

  | Margin-tuned | With ridge | Possession-tuned (plain) | Possession MSE, margin-tuned | Possession MSE, possession-tuned |
  | --- | --- | --- | --- | --- |
  | 175.857 | 175.837 | 175.805 | 13,940.70 | 13,938.82 |
- **Substitution arms.** `gt-weight` and `foul-wide` (`--substitutions`) use their own R (`r_gt-weight`: garbage-time rows weighted 0.5 and no `garbage` control; `r_foul-wide`: the ≤120 s, lead 1–12 foul state) and their own M60. They use `xpm`'s P and B90, dated parents, h, b̂, γ and γ′, and nothing is refit (spec §7.2). `parameters.json` records `substitution_of: xpm`.

## v5 (#462): recursive ridge and fallback

`xpm-stack-v5` uses code commit `755d100` and the same command and upstream builds as v4, so only the stability-ridge rule differs. It took 63 s, with a peak RSS of 3.7 GB. Aggregates are in [xpm-stack-v5.json](xpm-stack-v5.json). It is not a freeze build. Every fit and every selection score uses games before 2023-07-01. The rule is spec §3.6 as amended by [ADR-0063](../DECISIONS.md#adr-0063--xpm-stability-ridge-recursive-anchor-responsiveness-bound-and-fallback-462).

**What was wrong with v4's ridge.** v4 shrank each parent toward the *unregularized* parent a season earlier. At κ = 10, where `xpm` ridge = 175.8373 against 175.8574 unregularized (−0.011%), the 2022–23 parent was a copy of the 2021–22 one:
- ‖ridge₂₀₂₂ − plain₂₀₂₁‖ = 0.0017, against ‖ridge₂₀₂₂ − plain₂₀₂₂‖ = 0.124;
- `B90_D` was 0.021 instead of 0.098, and `P_D` was 0.247 instead of 0.155.

No margin arm was stable after the ridge, and `w2-0` went from stable to unstable.

**The v5 rule.**
- The anchor is recursive: the parent dated *t* is shrunk toward the regularized parent dated *t*−1 (`stack.fit_recursive`).
- A strength is admissible only if its parents pass the stability rule and its 2022–23 parent keeps responsiveness ≥ 0.5 (`stack.responsiveness`, the share of the distance from anchor to the unregularized 2022–23 parent that it covers).
- Stable families are not regularized. If no strength is admissible, the unregularized parents are kept.

**In-season grid** (pooled inner-fold margin MSE, 2016–17 to 2022–23; U = unstable, S = stable; responsiveness in brackets):

| Arm | κ = 0 | 0.01 | 0.1 | 1 | 10 | Outcome |
| --- | --- | --- | --- | --- | --- | --- |
| `xpm` | 175.857 U | 175.856 U [0.82] | 175.842 U [0.35] | 175.836 S [0.13] | 176.157 S [0.02] | no admissible strength |
| `w2-0` | 175.493 S | 175.492 S [0.91] | 175.496 U [0.51] | 175.503 S [0.12] | 175.804 S [0.02] | stable, not regularized |
| `w2-50` | 176.677 U | 176.674 U [0.83] | 176.659 S [0.36] | 176.655 S [0.12] | 177.031 S [0.02] | no admissible strength |
| `raw` | 174.568 U | 174.571 U [0.88] | 174.585 U [0.44] | 174.608 U [0.15] | 174.893 S [0.02] | no admissible strength |
| `ctx-base` | 175.906 U | 175.904 U [0.81] | 175.889 U [0.34] | 175.885 S [0.13] | 176.216 S [0.02] | no admissible strength |
| `prior-box` | 176.024 U | 176.022 U [0.83] | 176.041 U [0.48] | 176.078 S [0.07] | 176.353 S [0.01] | no admissible strength |
| `stack-poss` (possession MSE) | 13,938.82 S | 13,938.82 S [0.85] | 13,938.82 S [0.36] | 13,938.91 S [0.05] | 13,939.10 U [0.01] | stable, not regularized |

κ = 0.001 and κ = 100 are in the JSON. They do not change any outcome.

**Correction (#473).** At `755d100`, `fit_recursive` re-solved the ridge at 2011, 2013 and 2017, the target seasons without canonical rows, on the same data as the season before. Each re-solve shrank the parent toward itself once more. The code now carries the previous ridge parent forward, as the unregularized parents already do. This changes the κ > 0 cells above, which are the values at `755d100`:
- the inner-fold MSE by up to 0.07 in absolute value (in both directions);
- responsiveness by up to 0.01;
- a few stability flags at κ ≥ 10.

No outcome changes. Rerun on the same pre-2023 Grams, every unstable margin arm still has no admissible strength, and `w2-0` and `stack-poss` are still not regularized. The largest responsiveness of a stable strength on an unstable arm is now 0.356 (`w2-50`, κ = 0.1). Every v5 arm uses κ = 0, so v5's parents, ratings and forecasts are unaffected.

**Reading (Experimental, pre-2023).**
- The ridge can make the stack stable only by freezing its newest weights. Every stabilizing strength leaves the 2022–23 parent ≤ 36% responsive to its own season.
- The MSE differences that drove v4's choices are at most 0.02 on about 175 (≈ 0.01%), well inside noise.
- **The stability falsification therefore stands unremedied** for `xpm` and four other arms, and every v5 arm uses unregularized parents.
- The instability itself is mostly a relative-change artifact on small weights. `xpm`'s failing weights are `P_D` (0.15–0.28 across the last five parents, up to 83% of its 2022–23 value) and `B90_D` (0 to 0.10, one flip). The other six weights move by at most 21%.

**Downstream changes from v4.**
- The 2022–23 `xpm` in-season parent is the plain fit: 0.350, 0.487, 0.176 and 0.193 on offense and 0.155, 0.610, 0.098 and 0.261 on defense, with h 2.47 and b̂ −2.05. Every 2023+ rating of a formerly regularized arm changes accordingly.
- γ is still 0 in every arm. `xpm`'s γ′ is 33.80 (v4: 33.93).
- The inner-fold table is v4's without the "with ridge" column: margin-tuned 175.857 and possession-tuned 175.805. On possession MSE, margin-tuned is 13,940.70 and possession-tuned 13,938.82.

## Back-to-back, replacement and forecast arithmetic

- `T_t = Σ_i XPM_i · m_i/48 − γ·Pen_t + b·B2B_t` (points per 100). B2B_t is 1 when the team played any official game (`002`, `004`, `005` or `006`) on the previous calendar day. The game signal is `(pace/100)·(T_home − T_away)` with #39's frozen pace 99.92825203252032 (asserted against the 2021-22 and 2022-23 team logs at build time), and `home_edge_points = pace/100 · h` for the parent.
- Unrated projected minutes (no row readable on the date) are valued at −2 per 100. In tuning this is a known offset moved to the target, so no weight scales it. `stack-poss` gives unrated players 0, as #355's possession predictor does.
- `overlap-load`: `ρ_k = Σ_i (m_i/240) r_ik / μ_k` for usage, assists, offensive and defensive rebounds, `Pen = Σ_k max(0, ρ_k − 1)`. `overlap-cos`: `S_t − S̄` clipped at 0. Exact arithmetic is tested.

## Sensitivity: canonical possession counts

`--npos canonical` uses the canonical rows' count as Npos, which is what the specification text says. A v1-era build with it (not kept) gave 2022-23 in-season weights about 17% larger (`R_O` 0.566, `R_D` 0.712), h 2.87, b̂ −2.39, γ′ 33.3 and the same instability verdict. The primary build uses box-log possessions (Original decision 1).

## Original decisions

1. **Npos is the box-log mean possessions for every season** (spec §3.6 says canonical rows). Canonical rows drop mid-possession-substitution possessions and count only 0.85 to 0.86 of the box-log possessions per game, so using them would scale weights by about 1.16 in 14 seasons and by 1 in the three seasons without canonical rows, and would not match the frozen pace the forecast uses (itself a box-log mean). The ratio is recorded in the parameters and the canonical option remains (`--npos canonical`).
2. **Centering is applied to each component** (equivalent to centering oXPM and dXPM, because it is linear). The ratings and the tuning use the centered components.
3. **Unrated means not in the as-of universe.** Season-ahead: no `prior_ahead` row with `as_of_day <= d`. In-season: not in the cutoff's rolling universe. A rated player with no R or M60 row has that component at 0.
4. **Replacement as a tuning offset.** −2 per 100 is applied to unrated projected minutes both in the forecast and, as a known offset, in the margin regression.
5. **Game to cutoff.** A game is rated at the latest cutoff at or before its date (weekly through 2022-23, daily from 2023-24). Games in the three seasons without in-season components (2011-12, 2013-14, 2017-18) are forecast with the season-ahead layer and are marked `ahead-fallback`; they do not enter γ or γ′.
6. **Parent origin** is the next season's opener, capped at 2023-07-01 (the 2019-20 bubble ends after 1 July).
7. **Stability verdict and remedy.** Evaluated on the primary `xpm` in-season stack; the same verdict switches the ridge on for every arm and both objectives (from v5, #462, a family that is already stable is not regularized and no admissible strength means no ridge); the remedy applies to the in-season stacks only (the rule is stated for in-season weights); strength is chosen per arm and objective on its own inner folds, on the Original grid above. A reference weight of exactly 0 counts any nonzero parent weight as a move (literal reading).
8. **`stack-poss`** has no context or home terms (the spec's level-only form), unrated players contribute 0, and its game layer fixes the signal coefficient at 1 and fits only h and b̂ by least squares.
9. **γ.** One value per arm, fitted on 2009-10 to 2022-23 residuals under each game's dated parent (so a 2009-10 forecast uses a γ fitted through 2022-23, development-period label). The unconstrained value is recorded.
10. **Overlap inputs.** Rates are as of the game's cutoff (weekly, or the game day from 2023-24). A player uses his regular-season window [max(c−90, opener), c) if he has minutes in it, else last regular season. Padding uses S7's constants in possessions toward the league rate of the window (the previous season's when the window holds under 5,000 player-possessions, Original, not tuned). μ_k is the minute-weighted mean of the rates; z is the standardized padded 20-rate vector of §3.4 (minute-weighted mean and sd); S̄ is the mean of S over the season's earlier team-games, or last season's mean when fewer than 60 team-games precede (Original).
11. **Centering weights.** All of the season's possessions (regular and playoff) before the cutoff, offense and defense separately.
12. **Ratings schedule.** Seasons without in-season components get weekly snapshots from the opener to the last regular-season date; `static` uses the in-season schedule.
13. **Games.** 10 regular-season games with no single home team (equal or missing home flags) are skipped. Margins and B2B come from the pinned team logs.
14. **Identifiers.** `config_hash` is the SHA-256 of the arm's fitted-parameter JSON.
15. **Stale snapshots after the #353 daily cutoffs (v1 and v2 builds only).** In `xpm-stack-v1` and `-v2`, #353's daily 2023+ cutoffs ended at opener + 168 days, and its pre-2023 cutoffs are weekly. Every output day takes the latest cutoff snapshot at or before it (as-of safe), so later 2023+ days (for example 2024-04-12) were rated from a snapshot up to a few days old. From v4 (#425, `xpm-rolling-v4`) the daily schedule runs to the last regular-season date. This departs from §3.5's "P, B90 and M60 are recomputed daily for the evaluation seasons" (Original). The forecast table uses the same snapshot for a game's date.
16. **Season-ahead centering is per cutoff** (§3.7): `static` and the `ahead-fallback` seasons are re-centered at each output day and each game day with that day's possession weights, the same rule as the in-season path. When the previous season has no canonical rows (the 2012-13, 2014-15 and 2018-19 openers), the opening-day weights are the previous season's box-log possessions (Original), not equal weights. `stack-poss`'s possession Grams use the opener-centered snapshot (a constant shift is absorbed by its level, except through unrated players).
17. **Neutral sites.** The home column of the margin regression and `home_edge_points` are zeroed for games whose canonical rows all carry `offense_home == 0` (M11's context sign, `m11_run.py`). The canonical rows contain no such game, so no game is affected; the ten games with no single home flag are skipped as before.
18. **Provenance.** The build refuses a dirty `src` or `tests`; the manifest records the commit and `tree_dirty` and hashes `stack_run.py`, `stack_data.py` and `team_outcomes.py` too. S̄ is 0 when a game has no earlier team-game and no earlier season (never the season's own mean).

## Notes for #355

- The native game head is fit on `signal_b2b_refit` (the b̂ signal, spec §4 and §7); `signal` (−1.70) is used at scoring only. `home_edge_points` is added to either.
- M11's canonical loader gives non-LEBRON models a cold value of 0 (`m11_ratings.py`), so #355 must supply xPM's −2 game replacement value itself; the forecast table already applies it to unrated minutes.
- `gt-weight` and `foul-wide` need RAPM and M60 arms that #353 did not build. #355 recorded their omission. #428 builds them (v4).
- Report both the plain-parent and ridge γ′, and the unregularized and regularized weights.

## Risks and caveats

- The primary `overlap-load` is a null (γ = 0). #355's `overlap-off` equals `xpm` there, so the `overlap-cos` arm carries the penalty test.
- **v2 only:** pre-2023 parents of the in-season stack were shrunk onto the 2022-23 weights, so pre-2023 ratings were in-sample with respect to those weights. v3 and v4 used the lagged anchor (#426), and v5 uses no ridge because no strength is admissible (#462). Evaluation seasons were never affected.
- The inner-fold comparison is pre-2023 only and differences are small; none is a result about 2023 onward.
- Static-attribute caveats of #353 apply to P (birth dates and roster `exp` fields were recorded later).
- Real-data runs are not in CI; the tests cover leakage, dating, arithmetic and the adapter on synthetic data.

**Known limitation (Original, disclosed after review).** In the box-only seasons 2011-12, 2013-14 and 2017-18 the season-ahead fallback is centered all season on the previous season's canonical possession weights (§3.7 literally, since the current season has no canonical rows). Box-log-weighted means are then offset by up to about −0.17 per 100 on offense (2017-18) and −0.09 on defense (2013-14). This affects pre-2023 output only; a refinement would weight by current-season box-log possessions before the day.
