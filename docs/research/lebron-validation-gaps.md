# LEBRON validation: gaps and deviations (#318)

This lists where the #318 validation differs from, or does less than, the preregistration in [spec §7](lebron-methodology.md#7-preregistered-evaluation-for-318) and the issue's acceptance criteria. It also covers design choices that a reader needs in order to interpret the results. Every item was fixed before the freeze record ([lebron-freeze.json](lebron-freeze.json)) was committed, and no 2023+ outcome informed any of them. The results are in [lebron-validation.md](lebron-validation.md).

## Not done, or done partially

| Preregistered item | What was done | Why |
| --- | --- | --- |
| Margin RMSE, log loss, calibration and week-clustered intervals "for every arm" | Primary arms and comparators only. Ablations are scored on possession MSE, the primary metric. | Each team-game arm needs its own pre-2023 margin head. 22 more daily heads would roughly double the runtime for secondary metrics. |
| Possession-MSE comparators `team_daily` and `hca` | Compared on games only | DARKO's harness produces possession predictions only for DARKO DPM, its box model and `ei_daily`. |
| Prediction of next-season independent RAPM | Primary, box-prior-only and zero-prior arms. Label: a zero-prior single-season ridge on unadjusted points with λ = 0.05 at row scale (about 0.35 at S8 stint scale), covering season s+1's regular season and playoffs. Players need 250+ possessions per side and must be rated at the end of s. | #28's independent targets end with 2022–23, so a label had to be fixed before the freeze. It is **Original**. The development pairs 2020→21 and 2021→22 are in-sample for λ and half-life selection. |
| Year-to-year stability, and descriptive vs as-of clocks | Variants A and N for both configurations, from the published #317 build | Only A and N are published as-of (#317). `lebron-2026` descriptive stability is inflated, because consecutive 10-season windows overlap. |
| Agreement with published LEBRON (#322) | Current `/data/` files; one as-published Wayback snapshot per season; restatement; boxLEBRON vs #316 and LA-RAPM vs #317. Aggregate statistics only, after the freeze. | GitHub third-party copies (secondary tier) and the maintainer-run live API captures (route (c)) are not used. The Wayback snapshots and the `/data/` files cover the same seasons at first-tier provenance. The off-season window starts on April 15, which falls inside a season that ended late, such as 2020–21; no pick here is affected. The boxLEBRON page comparison uses its latest snapshot (2026-06-14) and is a current-version comparison. 2009–10 to 2019–20 have no off-season snapshot. The 2020-12-27 database snapshot is used and labeled. It postdates the next season's start, so it deviates from the issue's "dated before the cutoff" rule. Seasons before 2013–14 match only players in the current files' Basketball-Reference map. |
| Wins Added | Not built | It was optional in #317. |

## Design choices that shape the results

- **No context or home-court term in possession predictions.** LEBRON predicts level + Σ O − Σ D, faithful to S8's covariate-free design. DARKO adds `context @ γ`, and EI uses its own context. This is a structural handicap on the primary metric that LEBRON's ratings cannot overcome. The team-game metrics are unaffected, because every arm there is calibrated through its own margin head.
- **Possession level.** The level is the fit window's (decayed) mean of unadjusted points. For the `2026` window it is a decayed 10-year mean, which lags the upward scoring trend. This is the level #317's half-life selection used.
- **λ for ablations:**
  - Each window uses its own frozen λ: the season window takes classic's λ and the decay window takes 2026's. So the window-swap arms change the window and its λ together, as one element.
  - Zero-prior arms use their own λ, selected before the freeze. The method matches #317's forward-chaining selection, but with a zero prior.
- **Hard roles** come from a counterfactual #316 build (`lebron-box-prior-hard-v1`). In it every #315 membership is one-hot at its most probable archetype, and X, μ and the ridge are refit. For `lebron-classic` the descriptive roles are already one-hot, so only the as-of memberships change.
- **The centering-off ablation is close to a no-op by construction.** The ridge has a free intercept, which absorbs a constant shift in the prior, and final ratings are re-centered. Only the variation in #316's centering constant across dates and seasons remains. That holds for `2026` (±0.03). For `classic`, whose constant varies more, the effect is detectable: +0.89 [+0.28, +1.74] in 2025–26.
- **Padding (iv)** has no value on a player's first game of a season. The prior then falls back to his latest earlier value.
- **Lineup knowledge.** As-of box priors dated on the game day are pre-game values, computed from earlier games. Only players who play that day have one, so a team-game prediction can use a prior one game fresher for players who play. The effect is negligible, and it is inherited from #316/#317's row design.
- **Unknown players.** In team-game predictions, a player with no rows and no box prior gets −2.7, S1's replacement level. In possession predictions such a player is rated about 0.
- **`lebron-classic` vs `lebron-2026`** is reported as a descriptive contrast and is not ranked (§7). The results JSON's `verdict` field on that contrast is mechanical.
- **Team-game calibration heads.** §7 asks for "matched #39 calibration". Every primary arm is reported under two frozen heads: `ei39` (the #39 head, the literal reading) and `own` (a head fit on 2021–23 games before the freeze, the same construction DARKO DPM's comparator uses in its harness). The conclusions state both, and the readings differ: under `ei39`, neither primary can be told apart from DARKO or EI, except a `classic` log-loss gain over EI in 2025–26.

## Provenance labels

| Data | Label |
| --- | --- |
| 2023–24 and 2024–25 `gold` | Previously inspected |
| 2025–26 `silver` | Development-exposed (ADR-0051) |
| `lebron-classic` | External constants (boxPIPM, S7 X) fit on seasons that overlap development. #315's classic role rules were revised after a face-validity review that included 2023–26 (spec §7). |
| Pre-freeze exposure | On 2026-12-03, about 20 rows of 2014–15 boxLEBRON were seen; no LEBRON values (#322). No selection used them. |

## Replay

The freeze record was committed at `96a711e`. Its `code_commit` is `332ee00`. The scored run started from a later working tree, after the agreement module had been added. Its 20 frozen dependency files were byte-identical to `332ee00`, as the results' `code_sha256` shows. After it finished, `main` changed one frozen dependency, `bil/models/ei_2025_silver_replay.py`: OpenRAPM (#374) added an optional keyword argument whose default leaves this module's output unchanged. `evaluate`'s guard compares file hashes, so it will refuse a rerun on later commits. To replay, check out `96a711e` (`darko/validation.py` on `main` is byte-identical to the frozen version).
