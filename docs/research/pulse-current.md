# Current PULSE v1 (#360): build report

**Status:** built, and passes the specified checks. **No outcome scoring has been done.** #361 scores on the M11 harness after the freeze.
**Specification:** [pulse-methodology.md](pulse-methodology.md) §3.5–§3.8, as amended by ADR-0064, ADR-0066 and ADR-0067.
**Gate:** [pulse-kalman-gate.md](pulse-kalman-gate.md). It passed under the preregistered ADR-0067 joint-LR rule. Seed 2023's earlier failures are disclosed there.
**Build:**
- `data/processed/pulse-current-v1` (private, not committed), contract `pulse-current-issue-360-v1`.
- Source code at `e9f9a6f`. The manifest records HEAD `bae3663`, which is a docs-only commit on top. The tree was clean.
- θ comes from `data/processed/pulse-current-v1-fit/theta-fit.json`, with the same code.

## θ fit: exact block-filter MLE (§3.6)

**Window.**
- 2018-19 is cold-start burn-in.
- The likelihood counts 223,495 regular-season directed stints from 2019-20 to 2022-23. The last date is 2023-04-09, before the 2023-07-01 cutoff.
- Playoff and play-in rows update the state but are excluded from the likelihood (`include_in_loglik`).

**Procedure.**
- Concentrated σ_ε², central differences and ADR-0066 lower bounds.
- Two starts: the spec start and the ×0.25 dispersed start.
- One window pass takes 14.2 s, below the 120 s guard. The maximum cohort in the window is 696, below the capacity of 736.
- The fit took 6,210 s with 8 workers.

| Arm | ℓ̂ (both starts) | σ̂_ε² | q̂_O / q̂_D (per day) | Q̂_off,O / Q̂_off,D | σ̂_0,O² / σ̂_0,D² |
| --- | --- | --- | --- | --- | --- |
| `current_pulse` (primary) | −1,276,115.0316 (both; 34 iterations each) | 1.406 | 8.97e-4 / **1.4e-7 (bound)** | **1.4e-5 (bound)** / 0.254 | 1.299 / 1.344 |
| `drift-season` (q = 0) | −1,276,115.5767 (both) | 1.406 | 0 / 0 (fixed) | 0.289 / 0.250 | 1.427 / 1.344 |

**Reading (Experimental / Inferred).**
- **Starts agree** to within 1e-7 in both arms.
- **Daily drift adds almost nothing.** Freeing q_O and q_D gains 0.55 log-likelihood units, LR 1.09 on 2 df (p ≈ 0.58). This was disclosed in advance in ADR-0066 from the stress world (q̂ ≈ 1e-9 at NBA scale).
- **The fitted split of variance is not separately identified.** The primary fit moves offensive change from the offseason jump into within-season drift: 8.97e-4 × ~180 days ≈ 0.16 per season, against drift-season's Q̂_off,O of 0.29. Defensive drift sits at its bound.
- The synthetic gate showed the same weakly identified σ_0² / Q_off / q ridge (seeds 2023 and 2026). So θ̂'s components describe a split of the total variance, not separately identified physical quantities.
- #361 compares `current_pulse` with `drift-season` on the harness and should expect them to be close.

## Build (§3.5–§3.8)

| Item | Value |
| --- | --- |
| Runtime | 950 s |
| Peak RSS | 3.55 GB (budget 12 GB) |
| Runtime guard | Projected full block pass 45 s, below 3 h. Filter = `block`, so the diagonal fallback was not used |
| Cohort, full history (`current_pulse`) | Max 696; 1,829 evictions; 222 re-entries |
| Re-entry variance (median / p90 / max) | 2.12 / 2.85 / 3.78 |
| Max tracked variance | 4.48 |
| Daily rows per arm | 2,558,770 (2004-05 to 2025-26 regular seasons, every calendar day) |

**Arms (M11 model IDs).** These are the seven arms of §7: `current_pulse` (stacked prior), `current-ridge`, `current-lgbm`, `current-ridge-lgbm`, `kalman-off` (prior only, so no `uncertainty_std`), `kalman-diag` and `drift-season`.

**Checks on the built outputs.**

| Check | Result |
| --- | --- |
| Every calendar day from opener to last regular-season date present, per season and arm | Yes (0 gaps) |
| NaN o or d | 0 |
| `uncertainty_std` positive and non-null (six Kalman arms) | Yes |
| M11 adapter: `canonical_parquet` plus `checked_snapshot` (pregame clock, model ID, config hash, season) on 2008-12-25, 2016-02-15, 2023-12-01 and 2025-01-20 | Pass for all 7 arms |
| `current_ratings.parquet`: o = o_prior + o_delta_centered and d = d_prior + d_delta_centered | Max error 1.8e-15 over 2,040,668 rows |
| Determinism: identical rebuild into `pulse-current-v1-rebuild` | All 8 parquets byte-identical (SHA-256). `parameters.json` differs only in the wall-clock field `projected_full_pass_seconds` (44.6 vs 47.1) |

**Spread of `current_pulse` on each season's last regular-season date** (descriptive only; no outcomes):

| Season | sd(o) | sd(d) | Median `uncertainty_std` | Players |
| --- | --- | --- | --- | --- |
| 2004-05 | 1.23 | 0.73 | 1.57 | 526 |
| 2010-11 | 1.46 | 1.14 | 1.68 | 593 |
| 2016-17 | 1.43 | 1.17 | 1.74 | 665 |
| 2022-23 | 1.45 | 1.05 | 1.74 | 781 |
| 2025-26 | 1.52 | 1.16 | 1.73 | 801 |

## Leakage controls

- **θ.** The likelihood uses only pre-2023-07-01 regular-season stints. **No 2023+ data enters θ**, and no EPM or published PULSE value is read. The fit stage's loader still reads every possession season into memory, including the per-season plain RAPM fits and the level over all rows. Level is strictly as of each date and parents use seasons < p, so this cannot affect θ. Restricting the loader is a follow-up.
- **Rolling prior (§3.5).** Each as-of day d uses box games strictly before d, with decay evaluated at d. Off-days are evaluated in their own right, not borrowed from the next game day (#479 review). Parent stacks are the walk-forward Season PULSE v4 refits.
- **Filter states.** Each day's state is the post-update state of the last processed date strictly before d, carried forward by the drift model. No later date's drift or debuts enter (#479 review). Unit tests check append invariance on every calendar day, off-days included, for the block, diagonal and drift-season filters, and for the rolling prior.
- **Level μ_d.** It uses only earlier dates. The opening-month carryover uses only regular-season rows.
- **Not verified end to end on real data:** append invariance under a truncated real-data rebuild. Only the unit tests cover it.

## Limitations

- **`uncertainty_std`** is sqrt(var_o + var_d) from the marginal posterior variances. It omits 2 Cov(o_i, d_i), which the block filter carries in the cohort but does not export. It is exact for `kalman-diag`. #361 must state this definition.
- **θ's components** are weakly identified (see above). Only the total-variance behaviour is supported.
- **The ratings** have not been compared with any outcome. That is #361's job, under ADR-0057's post-freeze rules.
