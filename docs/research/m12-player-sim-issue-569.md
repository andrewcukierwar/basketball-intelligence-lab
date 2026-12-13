# #569 — Reconcile simulated player lines with every team event and score

Parent #48. Implementation: `src/bil/models/m12_player_sim.py`
(`m12-player-sim-issue-569-v1`), tests `tests/test_m12_player_sim.py`.
Evidence class: retrospective exploratory development (same label family as
#517's original/experimental contract). No #558/#559/#567/#568 module was
modified; this layer imports their public APIs.

Repair record: an independent review found two high-severity issues in the
first version — (B1) missed final separate-trip free throws generated an
offensive rebound chance only, dropping their defensive rebounds, with a
self-referential validator; and (B2) adoption verdicts that did not
implement the contract gates. Both are fixed below and all headline
numbers were recomputed on a fresh real run. The pre-repair rebound
“adopt” verdict is withdrawn (see Calibration).

## STEP 0 — event schema consumed, and the load-bearing gap

| Source | What actually exists (verified in source) | Consequence for #569 |
|---|---|---|
| `m12_simulation.GameDraw` | Aggregate `TeamCounters` + scores/pace/OT/deltas **only**. No per-event shooter/rebounder/assister/turnover actor, no trip→slice map | Per-event identities do **not** exist in #568 draws; they must be attributed in this layer from a recorded event stream |
| `m12_simulation.SimulationResult` | Draws + failure counts. Rotation draws are sampled internally (`store_lineups=False`), only `regulation_minutes` consumed for personnel centering, then discarded | #568 draws cannot be paired to a specific rotation/lineup from the public result |
| `m12_rotations.RotationDraw` | `minutes` (incl. OT), `regulation_minutes` (first 48 slices, sums 240), `normalized_minutes`, `active`, `starters`, `ot_periods`, `lineups` (frozenset of 5 per 1-min slice when `store_lineups=True`) | Regulation lineups/minutes consumed verbatim; OT handling below |
| `m12_shot_allocation` (#558) | `recent_attempt_profile`: per-minute 2PA/3PA/FTA rates + shrunk conversions; pure `allocate_slate` renormalises shares over eligible players | Shot/FT attribution weights (type-specific) |
| `m12_rebound_assist` (#559) | `recent_reb_ast_profile`: shrunk `oreb_rate`/`dreb_rate` (per opp. faced), `tov_rate` (per poss.), `ast_rate` (per teammate make faced); `TeamOpportunityBudgets` + `assisted_share_from_sums`; explicit team categories in `allocate_slate` | Rebound/turnover/assist weights + assisted share + unallocated categories |
| `m12_sparse_defense` (#560) | Steals/blocks/PF deterministic rate channels exist, but are **not wired** into the #568 event stream (no steal/block actor on simulated events) | Steals/blocks/PF **withheld** with typed flags (below); nothing fabricated |

**Frozen adaptation (documented deviation, forced by the schema):** because
#568 emits no events and no paired rotations, this module generates paired
event-level draws that reproduce the #568 transitions exactly — same
`team_line(1, rates)` trip-probability derivation, same
`adjusted_conversions` personnel shifts, same trip-uniform consumption
order on the #568 main stream — and records the per-event stream #568
aggregates away (`SimEvent`: kind, side, slice, trip, three/made/live
flags, FT context/linked attempt, rebound offence/defence, continuation
flag). Every generated draw is additionally passed through #568's public
`reconcile_draw` with `max_attempts_in_trip` populated. OT-extension slice
draws live on a separate fifth seed stream, off the main trip stream, so
paired generation is **bit-identical to #568 `simulate_games` counters at
the same seed/config** (regression-tested on the synthetic game, 300
draws including OT draws: team counters, scores, OT periods and pace all
equal). Attribution (shooter/rebounder/assister/turnover actor) then
happens entirely in this layer, from a separate seeded uniform stream.

OT minutes: following #568's frozen choice not to consume #567's OT
Bernoulli (a minutes-model assumption; game OT is decided by tied scores),
OT slices already present on a supplied `RotationDraw` are used verbatim,
and any further OT slices are extended by minutes-weighted sampling
without replacement over the active set (mirroring #568's reuse of
regulation-normalised rotation weights in OT). Regulation minutes therefore
equal the #567 draw exactly; minutes including OT equal the slices actually
consumed (240 + 25·OT team minutes).

## Attribution rules (per trip, slice-local)

For each event, the eligible set is the five players on court in that
one-minute slice for the relevant team. Weights are renormalised over that
slice (`renormalized_shares`): a sitting player's share is redistributed
exactly once within the slice, and slice shares always sum to 1.

| Event | Attribution | Explicit unallocated bucket |
|---|---|---|
| 2PA / 3PA | Shooter by type-specific #558 attempt-rate weights, renormalised over the on-court five | — (always a player; equal-weight fallback flagged if all weights are 0) |
| Separate-trip FTA | Shooter by FT weights over the slice (drawn once per trip) | — |
| And-one / dead-ball FTA | Shooter of the linked FGA (never redrawn) | — |
| Made FG | Assisted w.p. team `assisted_share` (#559 trailing assisted share; real CLI per team-game). If assisted: assister drawn among the **other** on-court teammates by renormalised #559 `ast_rate` weights — self-assist impossible by construction | `assist_unallocated` when no eligible teammate has positive weight (never forced); `unassisted_makes` otherwise |
| Rebound chance (missed FG, missed final separate-trip FT, missed and-one FT) | w.p. `team_oreb_share`/`team_dreb_share` → team category; else one on-court player of the rebounding team by renormalised #559 oreb/dreb weights (offence → possessing team, defence → defending team) | `oreb_team` / `dreb_team` |
| Turnover | w.p. `team_tov_share` → team violations; else one on-court player by renormalised #559 `tov_rate` weights | `tov_team` |
| Steals / blocks / personal fouls | **Withheld** (#560 not wired; live turnovers counted at team level only) | typed flags in `STAT_AVAILABILITY` |

Frozen team-category shares (0.17/0.15/0.07) are **pure labelled
assumptions, not estimated from #559 slates**; magnitudes are of the order
of #559's documented team-category means, but no #559 number is traced or
fitted here, and the defensive share in particular also absorbs #559's
proxy-overcount residual. Assisted-share fallback prior 0.55 (the real CLI
replaces it per team-game with the #559 trailing assisted share).

## Conservation (per-draw asserts, typed failures counted) — incl. B1 repair

`validate_player_draw` asserts on **every** draw (raising
`PlayerReconciliationError`; `simulate_player_games` counts failures by
type and excludes the draw *with the failure recorded* — totals are never
rescaled and draws are never silently deleted, and rotation
requested/succeeded counts are reported mirroring #568):

- Σ player points == team counters == scoreboard, per team; points identity
  `2·2PM + 3·3PM + FTM` per player;
- makes ≤ attempts per player (2PM≤2PA, 3PM≤3PA, FTM≤FTA); player attempt/
  make sums == team counters per type;
- assists + `assist_unallocated` + `unassisted_makes` == made FG; assister
  ≠ scorer and on court (asserted at attribution; aggregates re-checked);
- Σ oreb + `oreb_team` == offensive chances and Σ dreb + `dreb_team` ==
  defensive chances (each chance resolves exactly once);
- **Independent rebound identity (B1):** per possessing side,
  `own oreb_chances + opponent dreb_chances == missed FG + missed and-one
  FT + missed final separate-trip FT`, tallied from the shot/FT event
  stream (`MissTally`), never from the rebound-chance events themselves —
  so a missing/extra chance generation cannot self-certify. The tally's
  missed-FG component is also cross-checked against team counters.
  Generation now emits a rebound chance on *every* missed final separate
  FT (offensive iff the single continuation uniform #568 draws says so;
  equivalence with #568 is preserved because that uniform was already
  drawn on exactly those events);
- Σ turnovers + `tov_team` == team turnovers;
- inactive (0 minutes) and scenario-absent players exactly zero on every
  stat;
- regulation minutes sum to 240 and match #567 slice counts; minutes
  including OT sum to 240 + 25·OT and match the consumed lineup slices.

Real-run evidence (post-repair): **40,000 / 40,000 draws reconciled**
(1,000 draws × 40 games, zero typed failures). Tests tamper points,
minutes, scoreboard, chance counts and miss tallies in produced draws and
assert typed rejection; a scripted-uniform generator test drives a missed
final FT with a defensive rebound outcome and asserts it resolves exactly
once as a defensive rebound.

**B1 before/after (rebounds):** pre-repair sim rebound bias was −0.096
rows (defensive rebounds from missed final FTs, ~3.5/team-game, were
mostly missing); post-repair bias is **−0.003**. Rebound ΔMAE moved
−0.011 → −0.001 (relative +0.03%): the pre-repair “adopt rebounds” verdict
is withdrawn — under the contract gates below no stat is adopted.

## Outputs

Per player-game, from the joint draws: unconditional means, conditional
(played in draw) means with draw play-probability, 10/25/50/75/90
percentiles (unconditional and conditional; q10–q90 is the 80% predictive
interval, q25–q75 the 50% interval), and Monte Carlo SEs — for points,
attempts, FG makes, rebounds, assists, turnovers. Per-stat availability
flags are published in every summary/evidence payload: the six core stats
available; steals, blocks, personal fouls withheld with the typed reasons
above.

MC sensitivity (synthetic creator): points-mean MCSE 0.76 at 200 draws →
0.34 at 1,000 draws; assists MCSE 0.22 → 0.10 (∝ 1/√N as expected; seeded
streams reproduce identical lines draw-for-draw — tested).

## Absence scenario and covariance (synthetic)

Force-out of the top creator (home player 1, highest ast+tov weight — a
**rate-based** creator rule on synthetic shares only; the fringe-player
caveat documented for #559's per-minute creator rule would apply if this
rule were used on real data, and it is not used there) via the #567
`apply_scenario` confirmed-out scenario, same seed/config (1,000 draws):
the creator is exactly zero on every stat/minutes in all scenario draws,
while teammates absorb minutes and usage:

| Home player | Δ minutes | Δ points | Δ attempts | Δ FG makes | Δ rebounds | Δ assists | Δ turnovers |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1 (absent creator) | −36.0 | −29.15 | −23.20 | −10.40 | −8.63 | −6.61 | −3.81 |
| 2 | +5.1 | +7.36 | +5.76 | +2.52 | +1.60 | +1.59 | +1.02 |
| 3 | +4.6 | +5.29 | +4.16 | +1.82 | +1.44 | +0.96 | +0.64 |
| 4 | +5.5 | +4.39 | +3.48 | +1.54 | +1.74 | +0.82 | +0.45 |

(Team home points barely move, 113.68 → 113.85, because the #568
personnel conversion shift is the only team-level channel; the
redistribution is within-team, as intended.)

Within-team points covariance among the five home starters (baseline):
diagonal variances [116.3, 79.4, 65.8, 47.1, 33.5], mean off-diagonal
**−5.63** — versus the deterministic independence baseline of exactly 0
off-diagonal by construction in #558/#559 point forecasts. The negative
sign is the fixed team attempt budget competing across teammates,
partially offset by the shared pace draw. In the creator-absent scenario
the remaining starters' variances rise (e.g. player 2: 79.4 → 113.4) and
the mean off-diagonal is −5.44.

**Realised-covariance diagnostic (bounded, labelled diagnostic):** on the
real 40-game slice, starter-pair points-residual (actual − deterministic)
covariance across games averages **+9.03** over the 13 pairs with >3
shared games, while the sim's mean starter off-diagonal covariance is
**−6.20** (mean diagonal 74.90 vs pooled realised residual variance
75.24). The marginal variances match almost exactly, but the covariance
**sign does not**: realised starter scoring co-moves positively (shared
game environment), the sim's within-team competition dominates. This
diagnostic is reported, not hidden: sim within-team covariance is not
validated against realised covariance on this slice.

## Calibration vs deterministic forecasts (real 40-game slice) — contract gates

Bounded real run: the #568 40-game Gold 2024-25 slice (evenly spaced
stride over 1,225 eligible oriented games; #567 2,460 team-game panel),
1,000 draws/game, `#555` **priors** event mode (see Limitations), shares
from the pure #558/#559 recent-profile estimators (strictly-earlier
last-10, expanding league). Deterministic comparators are the pure
#558 `allocate_slate` (`neutral_shares_alloc`: points/attempts/FG makes)
and #559 `allocate_slate` (`opportunity_alloc`: rebounds/assists/
turnovers) cores at the #567 renormalised-240 expected minutes. Sim
**means** are minutes-matched by the labelled proportional rescale to
expected regulation minutes for scoring only (draws themselves are never
rescaled); sim **variances, quantiles and interval coverage are the
unscaled unconditional draw distributions** (labelled in the evidence
`matched_minutes_note`). n=1,270 player-game rows (pool = #567 candidate
pool; outside-pool participants excluded, see Limitations). Runtime
89.6 s end-to-end (loader 11.6 s).

Adoption gates (contract, “Other outputs”): ≥1% relative MAE reduction,
paired Monday-week 95% CI upper bound < 0 (10,000 draws, seed 535, via
#558's `_week_interval` reused by import), ≥20 nonempty weeks, and
independent reproduction (recorded as an external gate, never
self-claimed by this module). The 40 games span **25 nonempty weeks**, so
the weeks gate passes; every stat then fails the relative-reduction and
CI gates.

| Stat | n | MAE sim | MAE det | ΔMAE | rel. reduction | week-CI upper | bias sim | cov80 | cov50 | Mean verdict |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| points | 1270 | 4.849 | 4.821 | +0.028 | −0.59% | +0.063 | +0.09 | 0.900 | 0.687 | **withheld — retain deterministic** |
| attempts | 1270 | 3.275 | 3.263 | +0.011 | −0.34% | +0.029 | +0.14 | 0.904 | 0.699 | **withheld — retain deterministic** |
| fg_makes | 1270 | 1.824 | 1.822 | +0.002 | −0.13% | +0.013 | +0.04 | 0.909 | 0.736 | **withheld — retain deterministic** |
| rebounds | 1270 | 1.904 | 1.905 | −0.001 | +0.03% | +0.012 | −0.00 | 0.917 | 0.737 | **withheld — retain deterministic** |
| assists | 1270 | 1.370 | 1.336 | +0.035 | −2.59% | +0.048 | −0.06 | 0.919 | 0.768 | **withheld — retain deterministic** |
| turnovers | 1270 | 0.754 | 0.752 | +0.002 | −0.24% | +0.007 | −0.04 | 0.942 | 0.833 | **withheld — retain deterministic** |

ΔPoisson / ΔNB (r): points −0.003/−0.004 (2.46), attempts +0.000/+0.001
(3.30), fg_makes +0.005/+0.001 (3.44), rebounds −0.003/−0.003 (2.91),
assists −0.034/−0.021 (3.36), turnovers −0.001/−0.001 (3.21). Interval
labels (diagnostic only): points `calibrated_diagnostic` (cov80 0.900,
within nominal±0.10), all other core stats `overcover_diagnostic`
(0.904–0.942; note inclusive ≤-quantile coverage mechanically over-covers
discrete counts, and bench intervals are unconditional played/not-played
mixtures). Role slices (points): starters ΔMAE +0.015, cov80 0.858,
cov50 0.525 (near nominal); bench ΔMAE +0.034, cov80 0.920, cov50 0.761.

Interpretation, stated plainly: under the contract gates **no stat’s sim
means are adopted on this slice** — all six fail the ≥1% relative and
significance gates (weeks gate passes at 25). The pre-repair rebounds
adoption (ΔMAE −0.011 under a no-margin rule, on biased rebound chances)
is withdrawn. The sim’s value here is the coherent joint distribution
(intervals as diagnostics, covariance-vs-independence, absence scenario),
not better point means.

## Withheld stats

| Stat | Reason |
|---|---|
| steals | #560 channel not wired into the #568 event stream; live turnovers carry no steal actor in this simulator |
| blocks | #560 channel not wired; missed FGA carry no blocker actor here |
| personal_fouls | #560 channel not wired into the #568 event stream |

All six core-stat means are likewise withheld from downstream mean claims
and retained deterministic, per the contract gates — not hidden.

## Limitations

- **Inherited share estimators.** Shot/rebound/assist/turnover weights are
  the #558/#559 recent-profile estimators, including their budget-level
  bias caveat: #559 documented that the #558 adapter budgets run ~8–11%
  high, which drove its rebounds/assists MAE rejection at shipped pregame
  levels. #569's deterministic comparators use #568 `team_line` core
  budgets instead of the #558 adapter (labelled deviation; the adapter
  sets separate/and-one trips to zero), so det levels here are not
  numerically identical to #559's shipped arms.
- **#568 no-ratings real slice.** The real CLI joins no #548 ratings
  (inherited from #568 v1): personnel deltas are identically zero on the
  real slice, so real-slice covariance/intervals are pace + events +
  rotation driven. Personnel centering is exercised synthetically.
- **Event mode.** The bounded real run uses `--events priors` (#555 frozen
  channel priors) rather than #568's walk-forward loads, to keep the run
  inside the runtime budget (90 s vs #568's ~255 s, dominated by pilot
  loads); rates source is labelled in the evidence. Rerunning with
  `walk_forward` is supported.
- **OT slices** beyond those supplied on a rotation draw are
  minutes-weighted extensions over actives (#568 OT weight-reuse rule);
  #567's OT Bernoulli is not consumed (see STEP 0).
- **Covariance sign mismatch** vs realised residuals (above): sim
  within-team covariance is diagnostic, not validated.
- **Calibration pool** is the #567 panel candidate pool; outside-pool
  participants in sampled games are excluded from calibration rows (pool
  point sums need not equal team scores). Unconditional surface only
  (pool-absence = labelled proxy zero), as in the #558/#559 headlines.
- Team-category shares (0.17/0.15/0.07) are pure labelled assumptions,
  not estimated from #559 slates (code + evidence say so explicitly).

## Verification

- Targeted tests: `tests/test_m12_player_sim.py` — **18 passed**
  (per-draw conservation identities, independent miss-tally identity +
  tamper, B1 scripted-uniform missed-final-FT defensive rebound, slice
  renormalisation on sit events, assist eligibility/no-self/unallocated,
  rebound-once incl. team categories, inactive/scenario-absent zero,
  minutes incl. OT, tampered-draw rejection, withheld flags, seeded
  reproducibility, **bit-identity vs #568 `simulate_games`**, contract-gate
  verdict fixtures incl. the insufficient-evidence path, CLI
  refuse-inside-repo and refuse-overwrite for both outputs).
- Subset suite (`test_m12_player_sim` + `test_m12_simulation` +
  `test_m12_rebound_assist`): **60 passed**.
- `ruff check` + `ruff format --check` clean; `mypy` strict clean on the
  new module.
- Clean-copy import sim (pre-repair code; module import surface unchanged
  except additive): copied `src/` + `pyproject.toml` to a fresh directory,
  imported `bil.models.m12_player_sim` FS-free and simulated 5 draws.
- Real CLI bounded run (post-repair): `/tmp/m12-569-real-b1b2/evidence.json`
  (SHA-256 `65a46b9e1093cc499c56fd6dbbbd4dd3e4d9b3e3e166d82c1416ccd810c75144`,
  61K) + `player-lines.csv.gz` (201K, 1,318 rows = 24 synthetic baseline +
  24 scenario + 1,270 real), 89.6 s, 40,000/40,000 draws reconciled.

## Reproduce

```bash
PYTHONPATH=src /path/to/.venv/bin/python -m pytest tests/test_m12_player_sim.py -q
PYTHONPATH=src /path/to/.venv/bin/python -m bil.models.m12_player_sim \
  --data-root "$ROOT/data" \
  --output /tmp/m12-569/evidence.json \
  --forecasts-csv /tmp/m12-569/player-lines.csv.gz \
  --max-games 40 --panel-games 2460 --draws-per-game 1000 \
  --synthetic-draws 1000 --events priors
```
