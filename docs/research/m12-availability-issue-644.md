# Forecast availability and joint workloads under concurrent absences (#644)

**December 14, 2026 · Original design · retrospective replay (development evidence) · no prospective claim**

Module: `src/bil/evaluation/m12_availability.py` (`bil.evaluation.m12_availability`, version
`m12-availability-issue-644-v1`). Tests: `tests/test_m12_availability_644.py` (26 synthetic tests).
Evidence (repair rerun): `/tmp/bil644-v3/availability-evidence.json` (SHA-256 `1e4c60d4…977b28`,
runtime 174 s, peak RSS ≈ 0.72 GiB; exclusive-create, outside repo). Frozen modules
(#39, #170, #543, #545, #567, #637) imported read-only, never modified. The fixed
#544 trial is untouched; no #55/#170/#240/#544 artifact was modified, and no
reserved window was reused.

## Verdict: withheld (negative result; fallback retained)

| Gate | Result |
|---|---|
| Verified-label support on dev folds | **0 scored rows** — the only 2021–23 panel basis is historical proxy; a live claim is withheld by construction |
| Candidate vs strongest baseline (pure39, frozen #39), pooled MAE | **+0.5367** [+0.3443, +0.7771] week CI — candidate loses in both folds (+0.5596/+0.5139); vs workload39 (pool-restricted comparator) +0.2811 |
| Downstream (frozen EI ratings) | candidate − pure39: margin RMSE **+0.0317**, win log loss **+0.00174** — worsening, fails the nonworsening safeguard (vs workload39 +0.0076/+0.00064) |
| Retained fallback | `pure39` (frozen #39 `project_minutes`, strongest prespecified matched control); `workload39` remains the common-pool comparator (identical to proportional170/role543 at this origin) |

Does dated role + capacity beat prior workload alone on these folds? **No.** The
role-similarity candidate loses to frozen #39 in both folds (+0.5596 in 2021–22,
+0.5139 in 2022–23) and to the pool-restricted workload comparator (+0.286/+0.276),
and the #567 sampler mean loses to every deterministic arm again, reproducing its
published verdict. Absence conditioning
itself remains **untestable on witnessed labels** in 2021–23: there are no verified
pregame status weights, so no arm may invent vacancies from missing box logs.

## STEP-0 reproduction (before building, 2021–22 + 2022–23 dev folds)

| Baseline | 2021–22 | 2022–23 | Coverage |
|---|---:|---:|---|
| Pure #39 `project_minutes` union MAE (game-mean) | 7.4080 | 7.2095 | 1,230/1,230 reg games each fold, 0 empty projections |
| #543 transition screen (candidate-active MAE) | 0.16408 (n=49,598) | 0.16980 (n=50,138) | active fraction 0.8813 pooled (99,736/113,166); Δ vs proportional −0.00727 / −0.00675, pooled −0.00701 (published 2024–26 screen: −0.00525, fraction 0.8873 — reproduced as a constant, cohort itself is frozen to 2024–26) |
| #545 history arm, proxy basis (diagnostic only) | play Brier 0.1755, start Brier 0.1093, cond MAE 5.350 (n_played 25,374) | play Brier 0.1655, start Brier 0.1058, cond MAE 5.309 (n=25,313) | 38,139 / 37,053 scored rows |
| #567 sampler slice @200 draws (pinned in-module, 40 strided team-games/fold) | sim 8.3544 vs renorm 8.1970 | sim 7.8739 vs renorm 7.7186 | 0 infeasible / 8,000 slots per fold (published 2024–25 panel: sim 7.616 vs renorm 7.516 @5,000). An earlier unpinned scratch probe (8.340/7.875, hardcoded OT rate) is superseded by these pinned values |

Transition-screen vacancy slices (dev folds, pooled Δ): `[0,15)` −0.00538
(n=20,711), `[15,25)` −0.00597 (34,200), `[25,∞)` −0.00855 (44,825) — the #543
share estimator still beats proportional on whole transitions, as published.

## Common-origin design

Origin is the game date on strictly-earlier regular-season history (retrospective
proxy clock, as in #543 §5/#545); every fit is strictly pre-origin and <2023-07-01
(fail-closed in `validate_origin`), labels expand later origins only. Common pool:
the #545 recent-team candidate pool (last-10 positive box appearances, traded-away
omitted), regular games only, 2018–2022 pinned box snapshots via `checked_logs`.
Panel: 4,920 team-games / 2,460 games, 50 Monday weeks, paired coverage 1.000
(coverage ledger by season × arm in evidence: every expected game scored for
every arm, fallbacks counted separately), 1,241 outside-pool positive
appearances scored in the union with prediction 0.

Arms, all emitting unconditional regulation minutes at the common origin
(`pure39` on its own frozen-#39 pool, the rest on the common pool):

| Arm | Construction | 2021–22 MAE | 2022–23 MAE | Pooled |
|---|---|---:|---:|---:|
| `pure39` | frozen #39 `project_minutes` (paired arm, #654 B1) | 7.4080 | 7.2095 | 7.3087 |
| `workload39` | pool-restricted comparator (not frozen #39): last-10 mean norm minutes (zeros in), rescaled 240 | 7.6814 | 7.4473 | 7.5644 |
| `proportional170` | frozen `proportional_minutes`, m≡1 | 7.6814 | 7.4473 | 7.5644 |
| `role543` | frozen `role_minutes`, m≡1 → `no_vacancy` fallback = proportional | 7.6814 | 7.4473 | 7.5644 |
| `sampler567_mean` | #567 sampler mean, 200 draws/team-game, seed 567 | 8.0989 | 7.8806 | 7.9898 |
| `role_similarity_headroom` | candidate (below) | 7.9676 | 7.7233 | 7.8455 |

The identity of workload39/proportional170/role543 is a finding, not a shortcut:
with no verified status weight at this origin, #170/#543 have no vacancy to
redistribute and correctly fall back. Any dev-fold comparison that invented
outages from nonappearances would violate the stop rule. The candidate's vacancy
path (multipliers applied once, confirmed outs pinned to zero) is exercised
synthetically (tests) and cannot be exercised on witnessed dev labels.

**Why pure39 beats workload39 by ~0.26 pooled (7.5644 vs 7.3087).** They differ
in pool and estimator, not in origin. Decomposition (team-game means, evidence
block `pure39_gap_decomposition`): on a *common* union denominator the gap is
**+0.392** (workload 7.5638 vs pure39 7.1714) — the estimator/pool-prediction
effect; the own-union gap is only +0.256 because the larger workload pool
(15.28 vs 14.82 positive predictions/team-game) dilutes its own-union MAE by
≈0.14 relative to the common denominator. Mechanistically: workload39 averages
*regulation-normalized* minutes over the #545 regular-only candidate pool with a
fixed filled denominator of 10 team games, while frozen #39 averages *raw*
minutes over its BoxIndex last-10 (playoff appearances included in early-season
windows) and drops traded-away players by last-team — a slightly different,
empirically better weighting. The paired pure39 arm uses the identical frozen
projections as STEP-0 (fold MAEs match STEP-0 exactly: 7.4080/7.2095).

Candidate: conditional minutes shrunk (frozen pseudo-count 4) toward the
expanding strictly-earlier mean of the player's workload-tier × prior-start-role
group (tiers reused from #543 `tier_for_minutes`); unconditional
`P(play)·cond_adj` capacity-projected to 240 under cap 48 by water-filling.
Play/start probabilities are the frozen #545 history components for every arm
that emits them; prior starts are features, and confirmed starters from a
different origin are rejected by the transaction/alias clock gate. Note: that
clock gate (and confirmed-starter rejection generally) is exercised only in
synthetic tests — the real dev run passes `clocks=()` because no verified
transactions/status exist on these folds (#654 N4).

## Primary contrasts (candidate − baseline; negative favours candidate)

10,000 Monday–Sunday ET week resamples (seed 535) + whole-game sensitivity;
Holm over the declared family exactly as coded: three scopes (2021–22, 2022–23,
pooled), five candidate-vs-baseline contrasts per scope (15 tests total; Holm
within each scope, family size 5). Raw p-values at the 10,000-draw floor are
reported as **p < 2e-4**, never p = 0.0.

| Scope | vs pure39 | vs workload39 | vs proportional170 | vs role543 | vs sampler567 |
|---|---|---|---|---|---|
| 2021–22 | +0.5596 [+0.2923, +0.9394] | +0.2862 [+0.2341, +0.3360] | same | same | −0.1313 [−0.1541, −0.1077] |
| 2022–23 | +0.5139 [+0.2795, +0.8519] | +0.2760 [+0.2298, +0.3158] | same | same | −0.1573 [−0.1836, −0.1271] |
| Pooled | +0.5367 [+0.3443, +0.7771] | +0.2811 [+0.2469, +0.3135] | +0.2811 | +0.2811 | −0.1443 [−0.1625, −0.1252] |

All contrasts in all scopes: raw p < 2e-4, Holm-adjusted p = 0.001 (rejections
in both directions: the candidate significantly loses to pure39 and the
deterministic fallbacks and significantly beats the sampler mean). Game-cluster
CIs agree in sign/size (pooled vs workload [+0.2661, +0.2960]).

## Feasibility accounting (counted, never repaired)

- Sampler: 984,000 requested slots, **0 infeasible**, 0 fallbacks; every draw is
  exactly-feasible by construction (5 distinct, 240 reg, +25/OT) per #567.
- Point forecasts: 0 team-games with <5 positive predictions in any arm; all sums
  exactly 240. `workload39`/`proportional170`/`role543` exceed the 48 cap in 16
  team-games and `pure39` in 2 (uncapped by their frozen definitions — counted,
  not repaired); candidate and sampler never exceed 48.
- Candidate capacity projection feasible in 4,920/4,920 team-games on real data
  (`capacity_projected` label); the `infeasible_cap` fallback path is synthetic-tested.

## Probabilities, intervals, downstream

- **Verified labels: n = 0.** Play/start Brier on verified labels is `None` by
  construction; proxy-basis Brier (diagnostic only, never a verified claim):
  play 0.1755/0.1655, start 0.1093/0.1058 (2021–22/2022–23).
- Conditional interval coverage (played rows only, train-residual quantiles):
  80% → 0.786/0.800; 90% → 0.888/0.898. Sampler unconditional union coverage
  (mean over team-games): 80% → 0.893, 90% → 0.952 (different estimand, as in #567).
- Downstream with frozen issue-35 EI snapshots (diagnostic-tier ratings per the
  #637 audit; earlier-only pace 101.092… from #637; expanding Monday-week
  calibration checkpoints, min-30 pool else labelled fallback, 40/43 fallback
  games per fold; snapshot rule aligned to frozen #39 same-season semantics in
  the #654 repair with **no effect** on this run — 0 missing snapshots and
  downstream deltas vs workload byte-identical): pooled margin RMSE pure39
  13.6014, workload39/proportional170/role543 13.6255, candidate 13.6331,
  sampler 13.6366; win log loss 0.64122 / 0.64232 / 0.64297 / 0.64326.
  Candidate-minus-pure39 +0.0317 RMSE / +0.00174 log loss (vs workload39
  +0.0076/+0.00064) — **worsening**, so the nonworsening safeguard independently
  blocks any claim.

## Safety slices (candidate − workload)

| Slice | n games | Δ MAE | Rel. harm |
|---|---:|---:|---:|
| Concurrent proxy absences ≥2 (retrospective diagnostic; uses realized zeros, never a feature) | 1,176 | +0.1907 | +2.11% |
| Openings (early season, <5 team games considered) | 0 | — unsupported: last-10 window is prev-season-filled by construction |
| Changed teams (any `moved` player in pool) | 1,471 | +0.2960 | +3.88% |
| High workload (top baseline ≥30) | 2,420 | +0.2816 | +3.73% |
| Cold present | 0 | — unsupported: prior-box pool contains only positive-history players |

The candidate harms every supported slice beyond the 2% threshold.

## Support accounting

| Funnel | Count |
|---|---:|
| Expected regular games (dev folds) | 2,460 |
| Scored paired games (all arms, incl. fallbacks) | 2,460 (coverage 1.000) |
| Team-games / candidate rows (proxy basis) | 4,920 / 108,030 |
| Played (conditional participants) | 50,687 |
| Verified-roster/DNP scored rows | **0** |
| Outside-pool positive appearances (union-scored at 0) | 1,241 |

## Limitations and deviations

- No verified roster/DNP or pregame status basis exists for 2021–23; verified-label
  arms and vacancy conditioning are therefore withheld, not fabricated. This is
  the specified stop-rule outcome.
- Gold 2023–25 / Silver 2025–26 stress was **not run**: they are exposed
  post-selection panels, the dev gate already withholds, and no tuning on them
  is permitted. Recorded as `not_run` in the evidence.
- Downstream ratings are diagnostic-tier (tuning unverified, #637 audit);
  calibration is expanding-weekly because no EI snapshot predates the 2021 fold.
- Sampler mean at 200 draws/team-game (seed 567); MC error is small relative to
  the +0.43 gap to workload (and +0.68 to pure39).
- The first evidence run (pre-repair) exposed two bugs fixed before this run:
  the capacity feasibility test compared capped values instead of caps, and
  pre-fold downstream calibration had zero snapshot-backed games. Both are
  regression-tested; numbers above are from the repaired run only.
- #654 repair (B1): frozen #39 is now a paired arm (strongest control and
  retained fallback); diffs vs the `e39c2e8` evidence are limited to the pure39
  arm/contrasts, the wider Holm family (5/scope), p-value flooring, the pinned
  sampler slice, the season×arm ledger, and the snapshot-rule alignment (no
  numeric effect). STEP-0 #39/#543/#545 numbers are byte-identical.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.evaluation.m12_availability \
  --data-root "$ROOT/data" --output /tmp/bil644-v3/availability-evidence.json
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_availability_644.py -q
```

Output refuses overwrite and must stay outside the repo; the data tree is
read-only. Evidence JSON carries the module SHA-256 and all input pins.
