# #569 — Reconcile simulated player lines with every team event and score

Parent #48. Implementation: `src/bil/models/m12_player_sim.py`
(`m12-player-sim-issue-569-v1`), tests `tests/test_m12_player_sim.py`.
Evidence class: retrospective exploratory development (same label family as
#517's original/experimental contract). No #558/#559/#567/#568 module was
modified; this layer imports their public APIs.

## STEP 0 — event schema consumed, and the load-bearing gap

| Source | What actually exists (verified in source) | Consequence for #569 |
|---|---|---|
| `m12_simulation.GameDraw` | Aggregate `TeamCounters` + scores/pace/OT/deltas **only**. No per-event shooter/rebounder/assister/turnover actor, no trip→slice map | Per-event identities do **not** exist in #568 draws; they must be attributed in this layer from a recorded event stream |
| `m12_simulation.SimulationResult` | Draws + failure counts. Rotation draws are sampled internally (`store_lineups=False`), only `regulation_minutes` consumed for personnel centering, then discarded | #568 draws cannot be paired to a specific rotation/lineup from the public result |
| `m12_rotations.RotationDraw` | `minutes` (incl. OT), `regulation_minutes` (first 48 slices, sums 240), `normalized_minutes`, `active`, `starters`, `ot_periods`, `lineups` (frozenset of 5 per 1-min slice when `store_lineups=True`) | Regulation lineups/minutes consumed verbatim; OT handling below |
| `m12_shot_allocation` (#558) | `recent_attempt_profile`: per-minute 2PA/3PA/FTA rates + shrunk conversions; pure `allocate_slate` renormalises shares over eligible players | Shot/FT attribution weights (type-specific) |
| `m12_rebound_assist` (#559) | `recent_reb_ast_profile`: shrunk `oreb_rate`/`dreb_rate` (per opp. faced), `tov_rate` (per poss.), `ast_rate` (per teammate make faced); `TeamOpportunityBudgets` + `assisted_share_from_sums`; explicit team categories in `allocate_slate` | Rebound/turnover/assist weights + assisted share + unallocated categories |
| `m12_sparse_defense` (#560) | Steals/blocks/PF deterministic rate channels exist, but are **not wired** into the #568 event stream (no steal/block actor on simulated events) | Steals/blocks/PF **withheld** with typed flags (below); nothing fabricated |

**Frozen adaptation (deviation from the literal brief, forced by the
schema):** because #568 emits no events and no paired rotations, this module
generates paired event-level draws that reproduce the #568 transitions
exactly — same `team_line(1, rates)` trip-probability derivation, same
`adjusted_conversions` personnel shifts (`personnel_deltas` at /48),
same uniform consumption order (jump ball; per trip category, turnover
live/dead, FT order, shot process order), same caps — and records the
per-event stream #568 aggregates away (`SimEvent`: kind, side, slice,
trip, three/made/live flags, FT context/linked attempt, rebound
offence/defence, continuation flag). Every generated draw is additionally
passed through #568's public `reconcile_draw` on the reconstructed
`GameDraw`, so scoreboard/record parity with #568 is asserted, not assumed.
Attribution (shooter/rebounder/assister/turnover actor) then happens
entirely in this layer, from a separate seeded uniform stream.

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
| Rebound chance (missed FG, missed final separate FT, missed and-one FT) | w.p. `team_oreb_share`/`team_dreb_share` → team category; else one on-court player of the rebounding team by renormalised #559 oreb/dreb weights (offence → possessing team, defence → defending team) | `oreb_team` / `dreb_team` |
| Turnover | w.p. `team_tov_share` → team violations; else one on-court player by renormalised #559 `tov_rate` weights | `tov_team` |
| Steals / blocks / personal fouls | **Withheld** (#560 not wired; live turnovers counted at team level only) | typed flags in `STAT_AVAILABILITY` |

Frozen team-category shares (labelled assumptions, magnitudes from the
#559 documented team-category means): `team_oreb_share=0.17`,
`team_dreb_share=0.15`, `team_tov_share=0.07`; assisted-share fallback prior
0.55 (the real CLI replaces it per team-game with the #559 trailing
assisted share).

## Conservation (per-draw asserts, typed failures counted)

`validate_player_draw` asserts on **every** draw (raising
`PlayerReconciliationError`; `simulate_player_games` counts failures by
type and excludes the draw *with the failure recorded* — totals are never
rescaled and draws are never silently deleted):

- Σ player points == team counters == scoreboard, per team; points identity
  `2·2PM + 3·3PM + FTM` per player;
- makes ≤ attempts per player (2PM≤2PA, 3PM≤3PA, FTM≤FTA); player attempt/
  make sums == team counters per type;
- assists + `assist_unallocated` + `unassisted_makes` == made FG; assister
  ≠ scorer and on court (asserted at attribution; aggregates re-checked);
- Σ oreb + `oreb_team` == offensive chances and Σ dreb + `dreb_team` ==
  defensive chances (each chance resolves exactly once);
- Σ turnovers + `tov_team` == team turnovers;
- inactive (0 minutes) and scenario-absent players exactly zero on every
  stat;
- regulation minutes sum to 240 and match #567 slice counts; minutes
  including OT sum to 240 + 25·OT and match the consumed lineup slices.

Real-run evidence: **39,999 / 40,000 draws reconciled** (1,000 draws × 40
games). The single failure is a typed `NonterminatingSequenceError`
(OT/continuation cap) in game `0022400951`, counted in the evidence, not
rescaled or hidden. Synthetic block: 1,000/1,000 baseline and scenario
draws reconciled. Tests tamper points/minutes/scoreboard in a produced
draw and assert typed rejection.

## Outputs

Per player-game, from the joint draws: unconditional means, conditional
(played in draw) means with draw play-probability, 10/25/50/75/90
percentiles (unconditional and conditional; q10–q90 is the 80% predictive
interval, q25–q75 the 50% interval), and Monte Carlo SEs — for points,
attempts, FG makes, rebounds, assists, turnovers. Per-stat availability
flags are published in every summary/evidence payload: the six core stats
available; steals, blocks, personal fouls withheld with the typed reasons
above.

MC sensitivity (synthetic creator): points-mean MCSE 0.80 at 200 draws →
0.35 at 1,000 draws; assists MCSE 0.21 → 0.10 (∝ 1/√N as expected; seeded
streams reproduce identical lines draw-for-draw — tested).

## Absence scenario and covariance (synthetic)

Force-out of the top creator (home player 1, highest ast+tov weight) via
the #567 `apply_scenario` confirmed-out scenario, same seed/config
(1,000 draws): the creator is exactly zero on every stat/minutes in all
scenario draws, while teammates absorb minutes and usage:

| Home player | Δ minutes | Δ points | Δ attempts | Δ FG makes | Δ rebounds | Δ assists | Δ turnovers |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1 (absent creator) | −36.0 | −29.66 | −23.28 | −10.60 | −8.34 | −6.41 | −3.77 |
| 2 | +5.1 | +6.71 | +5.55 | +2.37 | +1.42 | +1.70 | +1.02 |
| 3 | +4.6 | +6.07 | +4.57 | +2.10 | +1.27 | +1.00 | +0.60 |
| 4 | +5.5 | +4.47 | +3.52 | +1.57 | +1.71 | +0.75 | +0.59 |

(Team home points barely move, 114.37 → 113.90, because the #568
personnel conversion shift is the only team-level channel; the
redistribution is within-team, as intended.)

Within-team points covariance among the five home starters (baseline):
diagonal variances [124.0, 85.4, 58.8, 45.0, 33.2], mean off-diagonal
**−5.15** — versus the deterministic independence baseline of exactly 0
off-diagonal by construction in #558/#559 point forecasts. The negative
sign is the fixed team attempt budget competing across teammates,
partially offset by the shared pace draw. In the creator-absent scenario
the remaining starters' variances rise (e.g. player 2: 85.4 → 110.2) and
the mean off-diagonal is −6.06.

**Realised-covariance diagnostic (bounded, labelled diagnostic):** on the
real 40-game slice, starter-pair points-residual (actual − deterministic)
covariance across games averages **+9.03** over the 13 pairs with >3
shared games, while the sim's mean starter off-diagonal covariance is
**−6.20** (mean diagonal 74.96 vs pooled realised residual variance
75.24). The marginal variances match almost exactly, but the covariance
**sign does not**: realised starter scoring co-moves positively (shared
game environment), the sim's within-team competition dominates. This
diagnostic is reported, not hidden: joint-sim *means* can still be scored
per-stat (below), but sim covariance is **not** validated against realised
covariance on this slice — claiming otherwise would be unsupported.

## Calibration vs deterministic forecasts (real 40-game slice)

Bounded real run: the #568 40-game Gold 2024-25 slice (evenly spaced
stride over 1,225 eligible oriented games; #567 2,460 team-game panel),
1,000 draws/game, `#555` **priors** event mode (see Limitations), shares
from the pure #558/#559 recent-profile estimators (strictly-earlier
last-10, expanding league). Deterministic comparators are the pure
#558 `allocate_slate` (`neutral_shares_alloc`: points/attempts/FG makes)
and #559 `allocate_slate` (`opportunity_alloc`: rebounds/assists/
turnovers) cores at the #567 renormalised-240 expected minutes — matched
minutes by construction; sim means are minutes-matched by the labelled
proportional rescale to expected regulation minutes for scoring only
(draws themselves are never rescaled). n=1,270 player-game rows (pool
= #567 candidate pool; outside-pool participants excluded, see
Limitations). Runtime 88.6 s end-to-end (loader 11.4 s).

| Stat | n | MAE sim | MAE det | ΔMAE | bias sim | ΔPoisson | ΔNB (r) | cov80 | cov50 | Mean verdict |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| points | 1270 | 4.845 | 4.821 | +0.024 | +0.09 | −0.004 | −0.006 (2.45) | 0.895 | 0.687 | **withheld — retain deterministic** |
| attempts | 1270 | 3.271 | 3.263 | +0.008 | +0.14 | −0.001 | −0.000 (3.30) | 0.902 | 0.701 | **withheld — retain deterministic** |
| fg_makes | 1270 | 1.823 | 1.822 | +0.001 | +0.03 | +0.004 | −0.001 (3.42) | 0.908 | 0.731 | **withheld — retain deterministic** |
| rebounds | 1270 | 1.894 | 1.905 | −0.011 | −0.10 | −0.002 | −0.002 (2.90) | 0.913 | 0.729 | **adopt joint-sim means** |
| assists | 1270 | 1.369 | 1.336 | +0.033 | −0.06 | −0.030 | −0.018 (3.36) | 0.919 | 0.768 | **withheld — retain deterministic** |
| turnovers | 1270 | 0.754 | 0.752 | +0.001 | −0.04 | −0.000 | −0.000 (3.26) | 0.943 | 0.833 | **withheld — retain deterministic** |

Frozen verdict rule (in `verdicts_from_scores`): adopt sim means only if
matched-minutes MAE does not lose to deterministic; adopt intervals only
if 80% coverage ∈ [0.50, 0.98] at n≥20. All six interval verdicts are
`adopt_sim_intervals_provisional` (coverage 0.89–0.94 — slightly wide,
consistent with #568's own margin-interval finding); steals/blocks/PF are
withheld outright. The MAE differences are small (≤0.033) except assists,
where the sim loses clearly; rebounds is the only adopted mean, by
−0.011. Slice by role (points): starters ΔMAE +0.007 (cov80 0.853, cov50
0.523 — near nominal), bench ΔMAE +0.031 (cov80 0.915, cov50 0.763 —
unconditional bench intervals run wide because the played/not-played
mixture is inside them). NB dispersion r≈2.5–3.4 per stat (method of
moments from sim draws); ΔNB tracks ΔPoisson closely.

Interpretation, stated plainly: at matched minutes the joint-sim means do
**not** beat the deterministic #558/#559 cores in this run (except
rebounds, marginally). That is the falsification rule working as frozen —
the sim's value here is the coherent joint distribution (intervals,
covariance-vs-independence, absence scenario), not better point means.

## Withheld stats

| Stat | Reason |
|---|---|
| steals | #560 channel not wired into the #568 event stream; live turnovers carry no steal actor in this simulator |
| blocks | #560 channel not wired; missed FGA carry no blocker actor here |
| personal_fouls | #560 channel not wired into the #568 event stream |

Each failing stat above (points/attempts/FG makes/assists/turnovers
means) is likewise withheld from downstream mean claims and retained
deterministic, per the frozen verdict rule — not hidden.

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
  inside the runtime budget (88 s vs #568's ~255 s, dominated by pilot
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
- Team-category shares (0.17/0.15/0.07) are frozen labelled assumptions
  from #559's documented means, not refitted here.

## Verification

- Targeted tests: `tests/test_m12_player_sim.py` — **13 passed**
  (per-draw conservation identities, slice renormalisation on sit events,
  assist eligibility/no-self/unallocated, rebound-once incl. team
  categories, inactive/scenario-absent zero, minutes incl. OT, tampered-
  draw rejection, withheld flags, seeded reproducibility, NB/Poisson
  helpers, scenario + covariance).
- Full suite (stacked base incl. #559/#568 modules): **2483 passed,
  4 skipped** in 136.6 s.
- `ruff check` + `ruff format --check` clean; `mypy` strict clean on the
  new module.
- Clean-copy import sim: copied `src/` + `pyproject.toml` to a fresh
  directory, imported `bil.models.m12_player_sim` FS-free (no data reads
  at import; creates no files) and simulated 5 synthetic draws.
- Real CLI bounded run: `/tmp/m12-569-real-final/evidence.json`
  (SHA-256 `bc2822c315df41e0c7cdfffbbbe59dda40d55d6805c30e470b178df55c347999`,
  49K) + `player-lines.csv.gz` (202K, 1,318 rows = 24 synthetic baseline +
  24 scenario + 1,270 real), 88.6 s. CLI refuse-overwrite and
  refuse-inside-repository verified by the shared guard (marker-walk
  pattern from #559); outputs written only under `/tmp`.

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
