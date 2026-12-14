# Forecast availability and joint workloads under concurrent absences (#644)

**December 14, 2026 · Original design · retrospective replay (development evidence) · no prospective claim**

Module: `src/bil/evaluation/m12_availability.py` (`bil.evaluation.m12_availability`, version
`m12-availability-issue-644-v1`). Tests: `tests/test_m12_availability_644.py` (22 synthetic tests).
Evidence: `/tmp/bil644-v2/availability-evidence.json` (SHA-256 `01349c68…786b9`,
runtime 187 s, peak RSS ≈ 0.72 GiB; exclusive-create, outside repo). Frozen modules
(#39, #170, #543, #545, #567, #637) imported read-only, never modified. The fixed
#544 trial is untouched; no #55/#170/#240/#544 artifact was modified, and no
reserved window was reused.

## Verdict: withheld (negative result; fallback retained)

| Gate | Result |
|---|---|
| Verified-label support on dev folds | **0 scored rows** — the only 2021–23 panel basis is historical proxy; a live claim is withheld by construction |
| Candidate vs strongest baseline (workload39), pooled MAE | **+0.281** [+0.247, +0.314] week CI — candidate loses in both folds |
| Downstream (frozen EI ratings) | candidate − workload: margin RMSE **+0.0076**, win log loss **+0.00064** — worsening, fails the nonworsening safeguard |
| Retained fallback | `workload39` (identical to proportional170/role543 at this origin, see below) |

Does dated role + capacity beat prior workload alone on these folds? **No.** The
role-similarity candidate loses to the recency/workload baseline in both folds
(+0.286 in 2021–22, +0.276 in 2022–23), and the #567 sampler mean loses to every
deterministic arm again, reproducing its published verdict. Absence conditioning
itself remains **untestable on witnessed labels** in 2021–23: there are no verified
pregame status weights, so no arm may invent vacancies from missing box logs.

## STEP-0 reproduction (before building, 2021–22 + 2022–23 dev folds)

| Baseline | 2021–22 | 2022–23 | Coverage |
|---|---:|---:|---|
| Pure #39 `project_minutes` union MAE (game-mean) | 7.4080 | 7.2095 | 1,230/1,230 reg games each fold, 0 empty projections |
| #543 transition screen (candidate-active MAE) | 0.16408 (n=49,598) | 0.16980 (n=50,138) | active fraction 0.8813 pooled (99,736/113,166); Δ vs proportional −0.00727 / −0.00675, pooled −0.00701 (published 2024–26 screen: −0.00525, fraction 0.8873 — reproduced as a constant, cohort itself is frozen to 2024–26) |
| #545 history arm, proxy basis (diagnostic only) | play Brier 0.1755, start Brier 0.1093, cond MAE 5.350 (n_played 25,374) | play Brier 0.1655, start Brier 0.1058, cond MAE 5.309 (n=25,313) | 38,139 / 37,053 scored rows |
| #567 sampler slice @200 draws (STEP-0 probe, 40 strided team-games/fold) | sim 8.340 vs renorm 8.197 | sim 7.875 vs renorm 7.719 | 0 infeasible / 8,000 slots per fold (published 2024–25 panel: sim 7.616 vs renorm 7.516 @5,000) |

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
(ledger: every expected game × arm scored, fallbacks included), 1,241 outside-pool
positive appearances scored in the union with prediction 0.

Arms, all emitting unconditional regulation minutes over the common pool:

| Arm | Construction | 2021–22 MAE | 2022–23 MAE | Pooled |
|---|---|---:|---:|---:|
| `workload39` | last-10 mean norm minutes (zeros in), rescaled 240 | 7.6814 | 7.4473 | 7.5644 |
| `proportional170` | frozen `proportional_minutes`, m≡1 | 7.6814 | 7.4473 | 7.5644 |
| `role543` | frozen `role_minutes`, m≡1 → `no_vacancy` fallback = proportional | 7.6814 | 7.4473 | 7.5644 |
| `sampler567_mean` | #567 sampler mean, 200 draws/team-game, seed 567 | 8.0989 | 7.8806 | 7.9898 |
| `role_similarity_headroom` | candidate (below) | 7.9676 | 7.7233 | 7.8455 |

The identity of the first three arms is a finding, not a shortcut: with no
verified status weight at this origin, #170/#543 have no vacancy to redistribute
and correctly fall back. Any dev-fold comparison that invented outages from
nonappearances would violate the stop rule. The candidate's vacancy path
(multipliers applied once, confirmed outs pinned to zero) is exercised
synthetically (tests) and cannot be exercised on witnessed dev labels.

Candidate: conditional minutes shrunk (frozen pseudo-count 4) toward the
expanding strictly-earlier mean of the player's workload-tier × prior-start-role
group (tiers reused from #543 `tier_for_minutes`); unconditional
`P(play)·cond_adj` capacity-projected to 240 under cap 48 by water-filling.
Play/start probabilities are the frozen #545 history components for every arm
that emits them; prior starts are features, and confirmed starters from a
different origin are rejected by the transaction/alias clock gate.

## Primary contrasts (candidate − baseline; negative favours candidate)

10,000 Monday–Sunday ET week resamples (seed 535) + whole-game sensitivity;
Holm over the declared family (3 scopes × 4 contrasts).

| Scope | vs workload39 | vs proportional170 | vs role543 | vs sampler567 |
|---|---|---|---|---|
| 2021–22 | +0.2862 [+0.2341, +0.3360] | +0.2862 (same) | +0.2862 (same) | −0.1313 [−0.1541, −0.1077] |
| 2022–23 | +0.2760 [+0.2298, +0.3158] | +0.2760 (same) | +0.2760 (same) | −0.1573 [−0.1836, −0.1271] |
| Pooled | +0.2811 [+0.2469, +0.3135] | +0.2811 | +0.2811 | −0.1443 [−0.1625, −0.1252] |

All pooled Holm-adjusted p = 0.0 (rejections in both directions: the candidate
significantly loses to the deterministic fallbacks and significantly beats the
sampler mean). Game-cluster CIs agree in sign/size (pooled vs workload
[+0.2661, +0.2960]).

## Feasibility accounting (counted, never repaired)

- Sampler: 984,000 requested slots, **0 infeasible**, 0 fallbacks; every draw is
  exactly-feasible by construction (5 distinct, 240 reg, +25/OT) per #567.
- Point forecasts: 0 team-games with <5 positive predictions in any arm; all sums
  exactly 240. `workload39`/`proportional170`/`role543` exceed the 48 cap in 16
  team-games (they are uncapped by their frozen definitions — counted, not
  repaired); candidate and sampler never exceed 48.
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
  games per fold): pooled margin RMSE workload39/proportional170/role543 13.6255,
  candidate 13.6331, sampler 13.6366; win log loss 0.64232 / 0.64297 / 0.64326.
  Candidate-minus-workload +0.0076 RMSE / +0.00064 log loss — **worsening**, so
  the nonworsening safeguard independently blocks any claim.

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
  the +0.43 gap to workload.
- The first evidence run (pre-repair) exposed two bugs fixed before this run:
  the capacity feasibility test compared capped values instead of caps, and
  pre-fold downstream calibration had zero snapshot-backed games. Both are
  regression-tested; numbers above are from the repaired run only.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.evaluation.m12_availability \
  --data-root "$ROOT/data" --output /tmp/bil644-v2/availability-evidence.json
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_availability_644.py -q
```

Output refuses overwrite and must stay outside the repo; the data tree is
read-only. Evidence JSON carries the module SHA-256 and all input pins.
