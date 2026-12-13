# #568 — Joint game simulation: shared pace, possession events, overtime

Parent #48. Implementation: `src/bil/models/m12_simulation.py`
(`m12-simulation-issue-568-v1`), tests `tests/test_m12_simulation.py`.
Evidence class: retrospective exploratory development (same label family as
#517's original/experimental contract). The simulator generates whole-game
score distributions from the component forecasts (#553 pace, #554 shooting,
#555 events, #567 rotations, #548/#546-shaped player effects) and keeps the
#556 deterministic team scores plus an independent-Poisson control as the
comparison baselines. No component module was modified.

## STEP 0 — API and rate map (verified in source)

| Source | API consumed | Denominator / meaning |
|---|---|---|
| `m12_team_counts.Rates` | `team_line(1, rates)`, `regulation_game` | `three_share`, `made_two_per_fga`, `made_three_per_fga`, `free_throws_per_fga`, `separate_trips_per_fga`, `and_ones_per_fga` are **per FGA**; `turnovers_per_possession` is **per expected-count possession P**; `ft_conversion`, `continuation` are probabilities (continuation conditional on a reboundable miss) |
| `m12_impact.ImpactRating` | duck-typed in `PlayerEffect.from_impact_rating` | off/def points per 100 possessions, `net = off + def`, prediction `I + sum_off − sum_def` ⇒ defence effects suppress opponent points |
| `m12_rotations` | `sample_rotations`, `deterministic_control`, `RotationDraw.regulation_minutes` | draw minutes sum to 240; sampler run with `fixed_ot_periods=0`, `store_lineups=False` (minutes accounting consumed; lineup tuples not retained) |
| `m12_events.CHANNELS` | priors for `tov_live_share` (0.55), `fouls_drawn_per_possession` (0.20) | live share is conditional on a turnover |
| `m12_shooting` | `prior_season_box_team` arm via `predict_from_aggregates` (real CLI) | per-FGA made rates of the #556 primary arm |
| `m12_pace` | `predict_schedule` `rolling_team` arm + `pace_sd` (real CLI) | shared expected pace and its predictive sd |

Conversions (all derived from the #556 expected-count budget at pace 1, never
re-estimated): per-trip probabilities are `team_line(1, rates)` counts —
`p_tov`, `p_separate`, `p_shot_start = 1 − p_tov − p_separate`.
`P(make|2PA) = made_two_per_fga/(1−three_share)`,
`P(make|3PA) = made_three_per_fga/three_share`,
`P(and-one|made) = and_ones_per_fga/made_per_fga` (clipped [0,1]).
Residual (dead-ball/bonus) FTA per FGA =
`free_throws_per_fga − 2·separate_trips − and_ones`, clamped at 0 and flagged
when negative. `fouls_drawn_per_possession` is carried for diagnostics only:
#556's `ft_rate` already aggregates ordinary + dead-ball + bonus FTA, so
minting FTA from `fouls_drawn` would double-count and break parity with the
#556 control (frozen simplification, stated here per the brief's alternative
reading and recorded as a deviation in the agent run).

## Frozen transition model

One shared pace draw per game, `Normal(pace_mean, pace_sd)` clipped to
[60, 140]; each team gets `round(pace48)` regulation trips, strictly
alternating after a jump-ball coin flip. There is no clock micro-model:
period boundaries are trip counts (regulation = 48 min; each OT = 5 min for
`max(1, round(pace48·5/48))` trips per team, Python `round`). Alternation
continues across period boundaries — the first OT trip belongs to whichever
team follows the last regulation trip (no fresh jump ball per OT; NB8
disclosure). Rotation weights are the draw's regulation-normalised minutes,
reused in OT.

| Trip outcome | Probability source | Scoring / next state |
|---|---|---|
| Turnover | `p_tov` per trip; live w.p. `tov_live_share` | 0 pts; control passes (live/dead counted for downstream #569) |
| Ordinary shooting-foul trip | `p_separate` per trip | exactly 2 FTA at `ft_conversion`; missed final FT rebounds (OREB w.p. `continuation` → continuation shot in same trip) |
| Shot start | remainder | 2PA/3PA by `three_share`; make by personnel-adjusted conversion; made: and-one w.p. `and_ones_per_fga/made_per_fga` (+1 FTA, missed FT reboundable); missed: OREB w.p. `continuation` → extra attempt in same trip, else defensive rebound and control passes |
| Dead-ball FTA | residual per FGA (above) | 1 Bernoulli FTA per FGA, no rebound/possession effect |

Accounting identities asserted on **every** draw (typed
`ReconciliationError`, draw failed and counted, never repaired):
`trips = turnovers + separate_trips + shot_starts`;
`fga = shot_starts + continuation_attempts` (attempts exceed trips only via
continuations); `fta = 2·separate_trips + and_ones + deadball_fta`;
`points = 2·made2 + 3·made3 + ftm` per team and vs the scoreboard; makes ≤
attempts; regulation+OT trips match the frozen rounding rules; OT periods
≤ 4 (`MAX_OT_PERIODS`) and continuation chains ≤ 12 attempts
(`MAX_ATTEMPTS_PER_TRIP`), else `NonterminatingSequenceError`.

## Personnel centering (AC1)

`delta = Σ_p (draw_minutes_p − expected_minutes_p)/48 · effect_p` per side
(the /48 is the #548 five-player-sum convention: player game weight =
minutes/48; PR #610 blocker B1 repaired the v1 /240, which understated every
personnel delta fivefold and personnel variance 25-fold),
expected minutes = #567 deterministic control renormalised to 240, draw
minutes = the draw's regulation minutes. Expected-rotation effects are
computed under the **same** skill state (fixed points, or the same per-draw
sampled effects), so a neutral lineup has adjustment **exactly 0** in both
modes (parity test). The pp100 delta becomes a common additive shift `d` of
both conversion probabilities,
`d = (delta_pp100/100 / fga_per_trip) / (2(1−ts) + 3ts)`, with the opponent's
defence delta subtracted. There is **no additive margin/bonus term anywhere**
(grep-asserted in tests); personnel move scores only through these
conversions. A seeded creator-absence draw (top creator's ~37 expected
minutes moved to a −1 off-effect bench player) moves the delta by exactly
`(36.9/48)·(−1−8) = −6.92` pp100 (≈ −6.85 points over a 99-possession game;
magnitude-asserted in tests), lowers the conversion shift (deterministic
assertion) and lowers simulated home points and margin (end-to-end, 2,500
paired draws). `skill_mode ∈ {fixed, sampled}` ×
`rotation_mode ∈ {expected, sampled}` are separable flags;
`compare_uncertainty_sources` reports the four cells with per-cell SEs and
paired (common-random-numbers) effect SEs: at the expected rotation the
skill main effect is identically 0 by centering construction, and skill
uncertainty enters only through its interaction with sampled rotations
(noise-dominated at the synthetic effect sizes — labelled in evidence).

## Outputs and controls

From the **same** draws: home/away score distributions (mean, sd, q05/q25/
q50/q75/q95), total, margin, win probability, OT probability, blowout
probability (`BLOWOUT_MARGIN = 20`, either side; home blowout also reported),
realised pace. Controls: (1) #556 deterministic `regulation_game` at mean
pace; (2) frozen independent-Poisson control — independent
Poisson(#556 points) per team (variance = mean; no OT, ties split 50/50
into win probability — NB6 repair; v1 counted ties as non-wins).

## Calibration headlines

Bounded real run (evidence `/tmp/bil-568-real-v2/evidence.json`, SHA-256
`80fd7dfa996247e06cb40a13c03f3f7e8c212a644f2dc905f9266dc366b88816`, 196K;
simulated draws identical to the v1 run — only the NB6 control tie-split
and added NB1/B2 diagnostics differ):
40 Gold 2024-25 games (evenly spaced stride over 1,225 eligible oriented
games; 5 unoriented scheduled games excluded), 1,000 draws/game, all 40 with
sampled #567 rotations (full 2,460 team-game panel), #553 rolling pace +
per-game pace_sd, #554 prior-season-box-team shooting, #555 `.control`
walk-forward events (2019–2024 loads). Zero failed draws in 40,000.

| Metric (n=40) | Sim | Poisson control / realised |
|---|---|---|
| Win log-loss | **0.6554** | 0.6724 (tie-split; v1 0.6760, edge −0.0206 → −0.0171) |
| Win Brier | **0.2310** | 0.2392 (v1 0.2409) |
| Margin coverage 50/80/95 | 0.600 / 0.925 / 0.975 | intervals slightly wide |
| Total coverage 50/80/95 | 0.350 / 0.825 / 0.925 | 50% interval narrow; 80/95 near nominal |
| Margin PIT mean / sd / KS | 0.524 / 0.254 / 0.113 | deciles [2,4,3,3,6,7,2,5,7,1] |
| Total PIT mean / sd / KS | 0.546 / 0.303 / 0.146 | deciles [2,6,4,4,2,4,1,4,8,5] |
| Mean sim Var(margin) vs realised resid. var | 281.5 vs 175.8 (ratio 0.62) | margin overdispersed |
| Mean sim Var(total) vs realised resid. var | 406.5 vs 464.4 (ratio 1.14) | total mildly underdispersed |
| Per-team resid. var (realised vs sim mean) | home 166.3, away 153.8 vs sim ≈176/side | **marginals are right** |
| Corr(home, away) | sim mean +0.182 vs **realised residual +0.451** | shared coupling too weak (B2 diagnosis) |
| OT probability | mean 0.023 | realised frequency 0.025 (1/40) |
| Mean blowout probability (\|margin\| ≥ 20) | 0.256 | — |

All frozen bars clear (margin-80 coverage, PIT KS, win log-loss vs control,
production-count MCSE), so the verdict is
**`retain_simulation_for_distribution_use_PROVISIONAL`** (NB4: the bars were
frozen in the same commit as the first results, so predeclaration is
unverifiable from git; the KS bar 0.20 is near the n=40 5% critical value
≈0.21; margin-80 coverage 0.925 runs ~2σ wide and total-50 0.35 ~1.9σ
narrow at this n). B2 diagnosis (corrected in PR #610 repair): per-team
marginal variances are already right (realised 166/154 vs sim ≈176), so the
margin/total variance-ratio mismatch comes from **too little positive
shared coupling** — realised residual corr +0.451 vs sim +0.182. The first
transition revision to consider is therefore a stronger shared game-level
component (larger shared pace effect and/or a shared scoring-environment
term), **not** cutting conversion variance, which would shrink the
already-correct per-team variances and worsen totals. Personnel deltas are
identically zero on this slice (no #548 join in v1 CLI): these headlines
test **pace + events** on the real slice (rotations affect only runtime
there); rotations/personnel are proven synthetically, magnitude-correct
post-B1.

## Monte Carlo / runtime budget

Frozen budget: ≤ 1.0 s per game at 2,000 draws on this host, including both
#567 rotation samplers. Measured (v2 rerun, NB9 subset means over 3 real
games): 0.42 s/game at 1,000 draws over the 40 calibration games (sampled
rotations); **0.83 s/game at 2,000 draws measured directly** (synthetic
0.84 s) — inside budget, no longer interpolated. MC sensitivity
(3 real games + synthetic):

| Draws | Runtime/game | MCSE win prob (subset mean) | MCSE margin mean (subset mean) |
|---|---|---|---|
| 200 | 0.084 s | 0.0348 | 1.15 pts |
| 1,000 | 0.416 s | 0.0156 | 0.52 pts |
| 2,000 | 0.832 s | 0.0110 | 0.37 pts |
| 5,000 | 2.08 s | 0.0070 | 0.24 pts |

Win probabilities are stable across counts (e.g. game 0022400061: 0.630 /
0.627 / 0.607 at 200/1,000/5,000). Production labelling: 1,000 draws/game
(MCSE ≤ 0.016 < 0.02 bar); 2,000 draws where the budget allows. Full real
CLI wall time ~255 s is dominated by the pinned #555 event loads
(6 seasons ≈ 218 s of the loader budget); evidence on disk 196K.
Dead-ball residual clamp (NB1): 0 clipped sides in 2,450 eligible sides
(min residual +0.0077/FGA) — the clamp never engages on this data.

## Falsification verdict rule (frozen)

Retain the simulator for distribution use only if **all** hold on the
calibration slice: margin 80% coverage ∈ [0.60, 0.95]; margin PIT KS ≤ 0.20;
sim win log-loss ≤ Poisson control + 0.02; MCSE(win prob) at the labelled
production draw count ≤ 0.02. Otherwise the verdict is
`retain_556_deterministic` and the failing bar names the transitions to
revise (shared coupling/pace, margin transitions, or personnel/
conversion — see the B2 diagnosis above). A pass is labelled
`retain_simulation_for_distribution_use_PROVISIONAL` (NB4). Verdict and
reasons are emitted by `verdict_from_calibration` and recorded in the
evidence JSON.

## Limitations

* No clock/period microstructure: end-of-period states, bonus situations,
  intentional fouls and garbage time are not modelled; period = trip count,
  and OT trips continue the regulation alternation (no fresh OT jump ball).
* Ordinary shooting-foul trips shoot exactly 2 FTA (a 3-point foul is not 3
  FTA) and only the final FTA of a trip is reboundable; continuation is the
  same channel probability for FG misses and FT misses (as in #556's lumped
  `misses`).
* Personnel adjusts shooting conversion only — not turnover, foul-trip,
  rebound or FT rates, for which #548 effects have no channel mapping.
* OT reuses regulation-normalised rotation weights; #567's own OT Bernoulli
  (a minutes-model assumption) is deliberately not consumed.
* Real CLI joins no #548 ratings (effects empty ⇒ personnel deltas 0 on the
  real slice); the mechanism is demonstrated synthetically and via the API.
  Joining per-origin ratings is the follow-up before any prospective use.
* Pace distribution is a clipped Normal around the #553 point/sd, not a
  refit; rate uncertainty beyond pace/rotation/skill sampling is not
  propagated in v1.

## Reproduce

```bash
PYTHONPATH=src /path/to/.venv/bin/python -m bil.models.m12_simulation \
  --output-dir /tmp/bil-568-real --data-root "$ROOT/data" \
  --draws-per-game 1000 --max-games 40 --panel-games 2460 --events walk_forward
PYTHONPATH=src /path/to/.venv/bin/python -m pytest tests/test_m12_simulation.py -q
```
