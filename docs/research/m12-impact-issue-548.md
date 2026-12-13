# Daily offensive/defensive impact with box priors and on-court updates (#548)

**December 12, 2026 · Original design · retrospective development replay on pinned historical artifacts · no prospective claim**

Module: `src/bil/models/m12_impact.py` (`bil.models.m12_impact`, version
`m12-impact-issue-548-v1`). Tests: `tests/test_m12_impact.py` (15 synthetic
tests). Inputs are reused, not modified: #546 daily skills
(`bil.models.m12_skills`, API objects — see “Route used” below), #547 split
ledgers and the fixed solver (`bil.models.m12_luck.fit_effects` over
`bil.models.rapm.reference._solve_rapm`, ridges 4000/8000), the SPM linear
prior (`bil.models.spm.fit_prior`), and the raw target verdict from #547
(`choose_for_548` → `raw`; no luck adjustment is applied anywhere here).

## Contract clarification (verified against the #346 doc)

The brief for this issue paraphrased the identity as
“net = off+def+intercept”. Verified against the contract docs, that is not
the #346 player-total identity: `docs/research/m11-benchmark-protocol.md`
(“Rating contract and clocks”) states each canonical row carries
`o_impact`, `d_impact`, `total_impact` and **“Total is offense plus
defense”**; `docs/research/m12-contract.md` likewise defines descriptive
net as the sum of the sides. This module therefore emits, per player per
origin, `net_per100 = off_per100 + def_per100` exactly (aliases
`o_impact`/`d_impact`/`total_impact` carry the same values), with
`prior_* + residual_* = off/def` per side, and carries the **scoring
intercept as a separate preserved field**. A possession prediction is
`scoring_intercept + Σ_off shares·off − Σ_def shares·def`; centering
adjusts that intercept by `+5·c_off − 5·c_def` so no prediction changes.
Tests assert all three identities on every synthetic rating and on the
real CSV (component sums hold within the CSV’s 6-decimal rounding).

## Scheme in words (folds, leakage barriers, cutoff)

For each evaluation season `Y` there are three disjoint label blocks:

```text
prior-fit seasons (<= Y-3)          residual window (starts Y-2)        eval season Y
─────────────────────────────       ─────────────────────────────       ──────────────
skill snapshot at season start  →   daily skill priors (as-of each      daily skill priors
zero-prior RAPM targets that        possession date) → prior offset;    (as-of each origin);
season (regular, 4000/8000)         weekly expanding-window fits of     weekly checkpoints
⇒ fit off/def prior coefficients    residual / on-court-only / prior-   score identical
  (SPM linear priors)               only intercept on raw points        regular possessions
```

| Fold | Eval season | Prior-fit seasons | Residual window starts | Status |
| --- | --- | --- | --- | --- |
| exploratory_2022_23_pre_cutoff | 2022–23 | 2019 | 2020 | exploratory only, excluded from verdict |
| gold_2023_24 | 2023–24 | 2019, 2020 | 2021 | primary (previously inspected) |
| gold_2024_25 | 2024–25 | 2019, 2020, 2021 | 2022 | primary (previously inspected) |
| silver_2025_26 | 2025–26 | 2019, 2020, 2021, 2022 | 2023 | primary (development-exposed) |

Leakage barriers, each enforced in code:

1. **Prior vs residual labels are disjoint.** Prior coefficients for fold
   `Y` are fit only on player-seasons `<= Y-3`; residual/oncourt training
   starts at season `Y-2`. `FoldSpec` refuses overlap and `evaluate_fold`
   asserts checkpoint training seasons never reach back into prior-fit
   seasons. No game’s possessions both estimate a prior target and train
   the residual that prior centers.
2. **Prior training examples are strictly-earlier.** A training example is
   the skill snapshot at the first regular game date of its target season
   (history strictly before that date, #546 clock) paired with that
   season’s own zero-prior RAPM effects. Same-season box games never enter
   the feature side of their own target.
3. **Residual checkpoints are strictly earlier.** Each weekly checkpoint
   (first regular game date of an Eastern week in the eval season) trains
   only on possessions with `known_day` strictly before that date, in an
   expanding window from season `Y-2`. Eval outcomes therefore train
   nothing in their own fold; earlier eval weeks legitimately enter later
   checkpoints (walk-forward updating, labelled by `residual_fit_through`
   on every rating row).
4. **Cutoff rule for skill selection.** Half-life/shrinkage parameters come
   from #546 `fit_params` on 2019–20 targets only (pre-cutoff). The dev
   arm *selection* (2021–23 outcomes) and uncertainty holdbacks are
   recomputed in this run from dev folds via #546 `score_targets` +
   `selection_table`, and are applied **only at origins on/after
   2023-07-01**; earlier origins use the candidate arm
   (`candidate_decay_shrunk`), labelled
   `candidate_provisional_pre_cutoff`, whatever map is supplied
   (`extract_skill_features`; synthetic test covers both sides of the
   cutoff). In this run the recomputed map is candidate everywhere except
   `fg3_pct=career_shrunk` (numerically identical there: its fitted
   half-life is “none”), and the recomputed holdbacks are exactly
   `ft_pct`, `stl_per_36` — the run fails closed otherwise.
5. **Daily clock.** Skill states come from the monotonic #546 `WalkEngine`:
   a game enters state only when played **and** observed dates are
   strictly before the origin. The residual part refreshes weekly (above);
   the prior part refreshes daily. A player’s rating carries across teams:
   team is never a filter in the skill walk, `team_id_at_origin` is the
   last prior appearance’s team (labelled), and the rating itself is the
   player’s.

The pre-cutoff fold is retained only as a labelled sanity check. Its
feature *exclusion* list (next section) is a design freeze based on the
published #546 dev holdbacks, which use outcomes that include that fold’s
own season — so that fold cannot be an honest primary fold and is excluded
from the verdict. All four folds are retrospective development evidence
(Gold previously inspected, Silver development-exposed); none is a
prospective claim.

## Priors, targets and channel inclusion

Offensive and defensive priors are separate SPM linear priors
(`bil.models.spm.fit_prior`: exposure-weighted, standardized, ridge 0.05,
unpenalized intercept; weights `exposure/(exposure+1000)`; training rows
need ≥250 side possessions and prior appearances > 0). Targets are
per-season zero-prior RAPM effects (4000/8000, unit weights, fractional
split-ledger exposures, regular season only), fit independently per
prior-fit season.

| Channel | Side | In prior? | Reason |
| --- | --- | --- | --- |
| `fg2_pct`, `fg3_pct`, `fg3_share` | offense | yes | supported |
| `rim_pct`, `midrange_pct`, `rim_share`, `midrange_share` | offense | yes | chart zones, supported |
| `fga_per_36`, `fta_per_36`, `ast_per_36`, `tov_per_36`, `oreb_per_36` | offense | yes | supported |
| `ft_pct` | offense | **no — excluded** | held back in #546 (dev cold coverage 0.850 < 0.90) |
| `dreb_per_36`, `blk_per_36`, `pf_per_36` | defense | yes | supported |
| `stl_per_36` | defense | **no — excluded** | held back in #546 (dev cold coverage 0.897 < 0.90) |

Sides are the canonical `FEATURES` groups (chart zones are offense
shooting). Held-back channels are absent from both feature index sets, so
mutating their rates cannot move any prior (tested). Fitted offense
coefficients (standardized, pp100 per SD) are dominated by `ast_per_36`
(+0.23…+0.29), `fg2_pct` (+0.21), `fta_per_36` (+0.19…+0.26),
`fga_per_36` (+0.18…+0.20) and `fg3_pct` (+0.15…+0.18), with `tov_per_36`
negative. Defense coefficients are tiny (`dreb_per_36` +0.04…+0.12,
`blk_per_36` +0.03…+0.06, `pf_per_36` ≈ 0…−0.02): in the emitted ratings
the prior part has SD ≈ 0.51–0.55 pp100 on offense but only ≈ 0.07–0.08
pp100 on defense. With steals held back, the box defense prior carries
almost no signal — a finding, not a tuning oversight (defense-model
comparison is #549, out of scope here). A luck-adjusted sensitivity was
**not** run: #547’s verdict is `raw`, and retesting adjusted targets under
this changed (weekly-refreshed) solver protocol is future work, stated
here rather than silently inherited.

## On-court residuals, recentering and uncertainty

For each checkpoint the residual target is `y_raw − prior_offset`, where
`prior_offset` sums the daily priors over fractional segment shares and
`y_raw` is raw control points ×100. The same fixed solver
(`fit_effects`, 4000/8000) fits the combined residual, the on-court-only
zero-prior RAPM, and (intercept only) the prior-only arm — all on the
identical training possessions, scored on identical eval possessions.

Recentering is per checkpoint, static within the week (deliberately not
recomputed over a shifting daily universe — the #403 level-shift lesson):
prior contributions are centered by their mean over training possessions;
residual effects by residual-window fractional possession exposures.
Both constants per side are recorded per checkpoint in the evidence. The
scoring intercept is adjusted so every possession prediction is preserved
exactly (tested). Cold players (no prior appearance) get league-fallback
skill rates, raw residual 0 (centered residual is the same constant shift
every player receives), and `fallback_status=cold_no_prior_appearance`;
players with skills but no window exposure are `no_residual_exposure`.

Uncertainty per side (stated in the evidence JSON) is

```text
Var = sigma2 / (diag(X'X) + ridge_side)          # diagonal ridge posterior approx.
    + prior training weighted MSE                # prior-model population variance
    + Σ_supported (coef_j/scale_j)^2 · sd_j^2    # skill SD propagation
SD = sqrt(Var);  net SD = sqrt(sd_off^2 + sd_def^2)
```

Skill SDs propagate only for post-cutoff, dev-supported, included
channels; pre-cutoff SDs are uncertified and contribute zero (flagged by
`arm_status`). The diagonal term ignores coefficient correlations and the
projected intercept — an approximation, labelled as such.

## Headline paired results (identical later possessions, actual points)

Δ is candidate − control in points²/100² (negative favours the candidate);
intervals are Monday–Sunday Eastern-week clusters, 10,000 draws, seed 535.
Whole-game intervals (sensitivity) agree in sign in every fold and appear
in the evidence JSON.

| Fold (n) | combined MSE | on-court MSE | prior-only MSE | combined − on-court Δ [95%] | combined − prior Δ [95%] |
| --- | --- | --- | --- | --- | --- |
| Gold 2023–24 (240,310) | 14053.51 | 14055.70 | 14071.24 | −2.19 [−3.14, −1.22] | −17.74 [−20.81, −14.90] |
| Gold 2024–25 (238,656) | 14252.22 | 14254.44 | 14273.14 | −2.22 [−2.91, −1.51] | −20.92 [−24.31, −17.76] |
| Silver 2025–26 (243,414) | 14154.97 | 14157.79 | 14175.11 | −2.82 [−3.84, −1.78] | −20.14 [−24.70, −15.73] |
| Gold pooled (478,966) | — | — | — | −2.21 [−2.78, −1.61] | −19.32 [−21.67, −17.07] |
| Exploratory 2022–23 (240,280) | 13945.39 | 13948.43 | 13958.14 | −3.04 [−4.08, −2.06] | −12.75 [−16.36, −9.24] |

Level-free (MSE − bias²) deltas have the same signs everywhere they
matter: combined − on-court level-free is −1.48 (2023–24), −2.22
(2024–25) and −2.24 (Silver), each with its week interval below zero;
combined − prior level-free is −17.4…−20.7. Mean errors stay small
(|bias| ≤ 1.1 pp100 for every arm/fold).

**Verdict vs baselines.** On development evidence the combined rating
beats *both* simpler baselines in every primary fold, on raw MSE and
level-free MSE, with week intervals wholly below zero against the
on-court-only arm (the stronger baseline). Per the issue falsification
rule the rating is therefore **not withheld on accuracy grounds** — but
Gold was previously inspected and Silver is development-exposed, so this
supports retaining the combined construction for further development
only; any adopting/prospective claim needs a fresh, untouched window.
The gain over on-court-only (≈2–3 MSE points) is offense-prior driven:
the defense prior is near-zero (above), so do not read this as validating
the defensive side. Diagnostics (small, no intervals): on traded-player
possessions (3.7–4.5% of eval) combined is best in every fold by small
margins; on cold-start possessions (1.1–1.7%, n≈2.6–4.2k) combined is
*not* better than on-court-only in three of four folds (differences
≤7 MSE points, diagnostic only) — cold players gain nothing measurable
from the prior beyond the league fallback, as expected.

## Outputs, timing and memory

The evidence JSON (outside the repo) carries per-fold metrics/contrasts,
checkpoint constants, prior diagnostics and audits. The ratings CSV
(428,732 rows) emits one row per player per eval-season game date for the
prior-evidence universe at that origin union players appearing that date
(`appearing_on_origin_date` distinguishes the scored debut inclusion;
393 rows are cold). Full run: **262.8 s, 3.03 GiB peak RSS** (2 threads;
runtime/memory and per-batch timings are non-byte-reproducible telemetry,
labelled in the JSON). Origin-day batches (snapshot + prior + seed for
one date) average 0.09–0.10 s, max ≈0.15 s; weekly checkpoint fits total
≈17 s per fold. Ratings are byte-identical between the 200-draw smoke run
and the 10,000-draw reference run (draws affect intervals only), SHA-256
`7cdfb3f46bdbc38cce1037fa72196ba3d3029b5a03c24b8f68b00311dfa06de6`.

**Route used for #546 inputs:** API objects (`WalkEngine.snapshot` →
`extract_skill_features`), not the #589 pregame CSV, which is a
single-origin export; the API route gives every origin and both arms.

## Limitations

- Retrospective proxies throughout: `observed_date` equals played date in
  the pins; Gold/Silver outcomes were previously inspected. Nothing here
  is prospective evidence.
- Regular season only; playoffs excluded from priors, residuals and
  scoring. Weekly (not daily) residual refresh — the prior is daily, the
  on-court part is weekly-expanding and labelled per row.
- Excluding `stl_per_36` (required by its holdback) leaves the defense
  prior with three weak channels; excluding `ft_pct` removes the most
  stable shooting fraction from the offense prior. Both exclusions are
  honoured-status decisions, not accuracy choices.
- Static per-checkpoint centering: exposure-weighted means are zero over
  the training window by construction, not over each day’s universe.
- Diagonal posterior-variance approximation (above); prior-model variance
  term is a population residual, so uncertainties are comparative, not
  calibrated posteriors.
- The exploratory pre-cutoff fold’s exclusion list is retrospectively
  informed (see Scheme); it is reported for sanity only.
- CSV universe includes realized appearances on the origin date (flagged);
  a witnessed pregame roster claim would need live roster evidence that
  the historical pins do not contain.

## Reproduction

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src PATH="$ROOT/.venv/bin:$PATH" OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
python -m pytest tests/test_m12_impact.py -q
EV=$(mktemp -d /private/tmp/bil548.XXXXXX)
python -m bil.models.m12_impact \
  --data-root "$ROOT/data" \
  --split-root "$ROOT/data/processed/stint-split-v1-reviewed" \
  --output "$EV/evidence.json" \
  --ratings-output "$EV/ratings.csv"   # both must not exist; outside the repo
```

Reference run (this note): evidence JSON SHA-256
`feac41dde2f6543561681f3e5ed4936357ea50b2b38edcaac802d5927256a186`, module
SHA-256 `873ae817250a3ac05c4fd97b56dfcd6ac7b32a6443f2e48358aa45f5bd947eb3`
(the JSON records `module_sha256`; it will differ after any later edit),
262.8 s, peak RSS 3.03 GiB at 2 threads. Loaders verify the pinned box,
features, age, pilot/row and split-ledger hashes before reading (via the
reused #546/#547 loaders); any mismatch fails closed.
