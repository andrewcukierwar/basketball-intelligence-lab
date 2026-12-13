# #567 — Feasible joint rotations and absence-uncertainty propagation

**Original engineering · [#567](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/567) (M12.8.1) · inputs [#545 availability calibration](issue-545-availability-calibration.md), [#170 availability-minutes protocol](availability-minutes-protocol.md), [#39 team outcomes](team-outcomes-protocol.md) · module `src/bil/models/m12_rotations.py` (`m12-rotations-issue-567-v1`)**

Retrospective **development** sampler only. It enrols no games, modifies no
#545/#170/#544 file, and imports the #545 panel/estimator APIs read-only. It
turns #545 per-player `P(play)`, `P(start|play)` and conditional-minutes
estimates into joint, exactly-feasible rotation scenarios (active set, five
starters, minute-by-minute lineups), and compares the simulated means against
deterministic controls on a bounded historical slice with realized labels.

## Verdict summary

| Question | Answer |
| --- | --- |
| Exact feasibility (240 reg, +25/OT, 5 distinct, confirmed-outs zero, 5 starters) | **Yes, by construction, verified on every stored-lineup draw** (scenarios + synthetic tests; panel draws are constructed by the same routine with `store_lineups=False`) |
| Marginal `P(play)` reproduced? | **Yes, within Monte-Carlo error that scales as `1/sqrt(N)`** (panel marginal MAE 0.0223 @200 → 0.0104 @1,000 → 0.0045 @5,000, against mean MC SEs 0.028/0.013/0.006) |
| Mean minutes beat the deterministic control? | **No.** Simulated mean-minutes MAE (union) 7.62 vs #170-style renormalized control 7.52 vs raw #545 expectations 7.80 on the 40-team-game panel — stable across draw counts, so not MC noise |
| Absence conditioning direction? | **Yes.** Forcing the top-2 out raises every remaining player's mean minutes; bench mean +5.5 normalized minutes vs base |
| Disposition per falsification rule | **Preserve the deterministic forecasts as the point forecasts.** The sampler is retained as the joint-scenario / uncertainty layer (intervals, absence scenarios), not as an improved point-minutes forecast |

## STEP 0 — exact #545 API surface used

Read from `src/bil/models/availability_calibration.py` (#545, merged) and
`docs/research/issue-545-availability-calibration.md`:

| #545 surface | Signature / fields | Use here |
| --- | --- | --- |
| `estimate(row, arm, train)` → `PointEstimate` | `p_play`, `p_start_given_play`, `p_start`, `cond_minutes`; `expected_minutes = p_play*cond_minutes` | Per-player sampler inputs (history arm) |
| history formulas (frozen) | `P(play)=(apps+1)/(G+2)`; `P(start\|play)=(starts+1)/(pos_apps+3)`; cond `(Σ active norm min + 32)/(apps+2)`; `P(start)=P(play)*P(start\|play)` | Inherited unchanged; arithmetic asserted in tests |
| `train_stats(rows)` → `TrainStats` | `p_play_base`, `p_start_given_play_base`, `cond_minutes_base` (league active mean) | Train base rates; required argument of `estimate` |
| `conditional_interval_quantiles(train_rows, arm, train, moved_specific=False)` | `{"80"/"90": {"pooled": (lo, hi)}}` train residuals `y_minutes_norm − cond` on played rows | Sigma for conditional draws: `(q95−q05)/(2·1.6448536)` |
| `HistoryIndex.candidate_pool(season, team, day)` + `build_historical_panel(index, seasons)` | recent-team candidate pool, basis `historical_proxy_recent_team` | **Historical eligibility source** (proxy pool; nonappearance ≠ verified DNP) |
| `build_snapshot_panel(snapshots, labels, index, slice_name, tier)` | #539 `GameInputSnapshot` members joined to #538 labels; bases `verified_roster_strict` / `retrospective_scenario` | **Snapshot eligibility source** (verified members); builder still refuses starter fields and tier mixing |
| `normalize_minutes(raw, ot)` | `raw*48/(48+5·OT)` | Realized and simulated normalized minutes |
| #545 verdicts | Historical 2024–25: history probabilities **retained** (play Brier 0.1712 vs 0.2227 base). 2026 Nov/Dec slices: **retain simple base rates + wider uncertainty** (effective-n 161 < 200 gate on Dec 1; history Brier worse than base on both 2026 slices) | Sampler inputs inherit these verdicts (see Limitations) |

#170/`team_outcomes` controls read, not imported at module load:
`availability_minutes._scale` / `roster_minutes` (proportional rescale to
`TEAM_MINUTES = 240`) defines the deterministic-control form;
`team_outcomes.project_minutes` is the #39 last-10 rescaled-240 projection
(not used as an input here — #545 history estimators supersede it for this
module). Importing `m12_rotations` performs **no filesystem access** and
needs no `duckdb` (numpy only, as in sibling M12 modules); the #545 history
loader is invoked lazily inside the CLI path.

## Sampler construction and dependence structure

Inputs per team-game (`PlayerInput`): eligible roster, `P(play)`,
`P(start|play)` (hence derived `P(start)`), conditional-minutes mean, optional
per-player `cond_sd` and total-minutes `minutes_limit`, and `confirmed_out`
(a hard gate requiring `P(play)=0`).

**Active set / starters — `starter_first` (default).**

1. Starter inclusion targets `pi_i = min(P(play)_i, λ·P(start)_i)` are
   water-filled so `Σ pi = 5`. A starter necessarily plays, hence the
   `P(play)` cap. Fewer than five players with `P(start)>0`, or caps summing
   below five, is an impossible input → typed `InfeasibleRosterError` before
   any draw. Players are never invented.
2. Starters are drawn by **systematic PPS sampling**: interval lengths `pi_i`
   (randomly permuted each draw) on a length-5 line, five equally spaced
   points at a uniform offset. Inclusion probability is exactly `pi_i` and
   exactly five distinct starters result.
3. Non-starters are active independently with
   `q_i = (P(play)_i − pi_i)/(1 − pi_i)` — the correct conditional
   `P(play | not starting)` under starter marginal `pi_i`. Using the
   unconditional `P(play)` for bench draws would double-count the starter
   probability and break the marginals; the adjusted form makes
   `pi_i + (1−pi_i)·q_i = P(play)_i` hold **exactly** before minutes
   feasibility conditioning (which is rejection-counted, below).

Dependence chosen: fixed-size negative correlation among starters
(systematic design); bench actives independent **conditional on** the starter
set; play indicators therefore negatively correlated through the fixed
starter count. An `independent` baseline mode (Bernoulli(`P(play)`) actives,
then Efraimidis–Spirakis weighted starter draw among actives) is retained for
comparison; its `<5 actives` conditioning visibly shifts marginals and it is
not the default.

**Conditional minutes (frozen form, exact).** Each active player's raw draw
is `Normal(cond_minutes_i, sigma_i)` clipped to `[0.5, 48]` regulation
minutes, where `sigma_i` is the player's `cond_sd`, else the config sigma,
else the frozen fallback `DEFAULT_CONDITIONAL_SIGMA = 6.0`. The real-data CLI
sets the config sigma from #545 pooled train residuals:
`sigma = (q95 − q05)/(2·1.6448536) = (11.655 − (−9.699))/3.2897 = 6.491`
(2023–24 train). This is a normal form quantile-matched to the #545 90%
residual interval — not an empirical residual bootstrap (stated limitation).

**Joint projection.** Integer minute targets are allocated proportionally to
the clipped draws under caps (game length `48+5·OT`, scenario minutes limit
floored to whole minutes, non-starters capped at `total_slices−1` because
slice 0 is the starter set), with a one-minute minimum per active player,
summing to exactly `240 + 25·OT`. Allocation is water-filled continuous
capped-proportional, then largest-remainder integer rounding under caps.

**Lineups (exact-feasible minute-by-minute).** Over `48 + 5·OT` one-minute
slices: slice 0 is exactly the starters; each later slice forced-includes
players whose remaining target exceeds the slices remaining after the current
one (provably ≤5 such players), then fills remaining slots by weighted
sampling without replacement with weights = remaining minutes. The invariant
`remaining_i ≤ slices_remaining` for all players plus the remaining-sum
identity guarantees a feasible completion at every slice; five distinct
eligible players are on court in every slice and all targets are met exactly.

**Overtime.** `ot_periods = 1` with probability `ot_probability` (else 0),
unless `fixed_ot_periods` overrides for a scenario (tests force 1 and 2).
Each OT period adds 5 slices / 25 team minutes under the same rule.
`DEFAULT_OT_PROBABILITY = 0.06` is a labelled assumed historical rate; the
real CLI substitutes the measured train-season (2023–24) rate **0.04797**
(118/2,460 team-games with OT > 0; strictly-earlier season, no eval-pool
leakage — hardening repair NB4) and records it in the evidence.

**Rejections.** A draw that is infeasible (independent-mode actives <5,
active caps summing below the team total, allocation/lineup failure) is
rejected with a recorded reason; each requested slot retries up to
`max_attempts_per_draw` (default 25) and is then recorded as an infeasible
slot. Impossible *inputs* (empty roster, <5 with `P(play)>0`, <5 startable,
caps summing below the regulation (or fixed-OT) team total in any mode
(hardening repair NB1), contradictory
confirmed-outs, out-of-range probabilities) raise typed errors
(`InfeasibleRosterError` / `RotationInputError`, both `ValueError`s) before
sampling — the sampler never fabricates players.

**Deterministic control.** Raw #545 expectations `P(play)·cond` are reported
unnormalized, plus a #170-style plain proportional renormalization of those
raw expectations to 240 (no caps — the #170 `_scale` rule). Minutes limits
and confirmed outs affect the sampler inputs; the control is computed on the
same (scenario-adjusted) inputs but keeps the plain proportional form.

**Late-clock separation.** Inputs are taken as given at the registered
origin (the #545 T−30 panel basis). No post-origin starter receipts or
outcome fields are read; #545's later-starter arm remains zero-row by design.

## Scenario fixtures (synthetic 12-player roster, 1,000 draws each, seed 567)

All five scenarios: 1,000/1,000 slots succeeded, starter count exactly 5 in
every draw, regulation sum deviation 0.0, confirmed-out minutes 0.0, every
stored-lineup draw passing `invariant_violations` (the CLI asserts this for
all 5,000 scenario draws).

| Scenario | What changes | Headline result |
| --- | --- | --- |
| base | — | Mean normalized minutes 36.6 / 34.5 / 31.8 / 29.2 / 26.9 (starters), bench 21.1 → 2.5 |
| two_absences | top-2 by `P(play)` confirmed out | Both 0.0 in every draw; remaining starters rise to 41.4 / 40.2 / 38.1; **bench mean +5.64** vs base |
| questionable_creator | top-usage player `P(play)=0.5` | Creator mean 36.6 → 19.5 norm minutes (simulated play freq ≈0.50); teammates absorb the rest jointly |
| minutes_limit | player 3 capped at 20 | Player 3 mean 31.8 → 18.6, never above the raw cap in any draw; one cap-sum rejection counted (rate 0.001), zero infeasible slots |
| short_roster | 8 eligible kept | All retained players' means rise (e.g. bench +2.52 on average); invariants hold with 8 eligible |

Marginal play frequencies in every scenario track their inputs within MC
error (marginal MAE 0.008–0.014 at 1,000 draws vs mean MC SE ≈0.01).

## Panel evaluation (2024–25 historical slice, 40 team-games)

Setup: #545 historical panel (train 2023–24, `n=38,314`; base rates
`P(play)=0.6726`, `P(start|play)=0.4742`, league cond mean 22.63). Point
estimates for 2024–25 rows use the history arm with 2023–24 train stats (the
frozen #545 construction; history arm retained on this slice). The evaluate
slice is 40 team-games evenly strided over the 2,460 date-sorted 2024–25
team-games (deterministic, bounded). Realized minutes are
regulation-normalized from `HistoryIndex.game_minutes`, **including** the 7
outside-pool appearances in the sampled slice in the union denominator
(predicted-roster DNPs and omitted participants both scored 0), aggregated
first per team-game, then over team-games. OT probability 0.04797 (measured
2023–24 train-season rate); sigma 6.491 (train residuals). 248,000 requested panel slots in
total (40 × (200+1,000+5,000)); **zero infeasible slots and zero rejections**
at every draw count in `starter_first` mode (starters alone always make the
cap sum feasible without minutes limits).

| Draws / team-game | Marginal MAE (play) | Mean MC SE | Sim mean-min MAE (union) | Renorm. control MAE | Raw control MAE | Coverage 80% / 90% (pooled union) | Runtime / team-game |
| ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| 200 | 0.0223 | 0.028 | 7.632 | 7.516 | 7.803 | 0.906 / 0.948 | 0.029 s |
| 1,000 | 0.0104 | 0.013 | 7.616 | 7.516 | 7.803 | 0.903 / 0.956 | 0.144 s |
| 5,000 | 0.0045 | 0.006 | 7.616 | 7.516 | 7.803 | 0.903 / 0.959 | 0.769 s |

Reading:

- **Marginals reproduce within MC error, with clean `1/sqrt(N)` scaling**:
  marginal MAE roughly halves from 200→1,000 and again to 5,000, tracking the
  MC SE at each count. The exact-fixture synthetic test (Σ`P(start)`=5 by
  construction) reproduces every `P(play)` within 0.04 at 2,000 draws
  (max deviation 0.015).
- **Point minutes do not improve on the deterministic control at any draw
  count** (simulated 7.616–7.632 vs renormalized 7.516; the +0.10 gap is stable from
  200 to 5,000 draws, i.e. it is not MC noise). The sampler's mean is pulled
  by the joint projection/caps/minimums away from the plain proportional
  optimum for MAE. Per the falsification rule the deterministic
  (renormalized/raw) forecasts are preserved as point forecasts; sim means
  beat the *raw* unnormalized expectations (7.80), as expected since raw
  #545 team sums are not constrained to 240.
- **Interval coverage (unconditional, union denominator)** over-covers:
  ≈0.903 at nominal 80% and ≈0.959 at nominal 90% (5,000 draws). This is a
  different estimand from #545's played-rows-only conditional coverage
  (0.896 at 90%): unconditional intervals must span the play/no-play mixture
  (mass at 0 plus conditional minutes), which widens them. They are honest
  scenario intervals, not calibrated 80/90% *conditional* intervals.
- **Teammate workload correlation (diagnostic):** pooled Pearson correlation
  of paired roster-player normalized minutes across games, symmetrized over
  ordered pairs i ≠ j (hardening repair NB3), is −0.057 (simulated, 5,000
  draws) vs −0.055 (realized) — both weakly negative and
  close. Labelled diagnostic only: pooling across games mixes between-game
  heterogeneity with the within-game fixed-total negative dependence, so
  closeness should not be read as a within-game covariance validation.
- **Runtime** is sampler-only per team-game (lineups not stored in panel
  mode; stored/verified in scenario mode): 0.029 s @200, 0.145 s @1,000,
  0.769 s @5,000 — linear in draws. Full CLI wall time ≈41 s including panel
  load and scenarios.

Scenario conditioning (synthetic; no realized labels needed): absences raise
teammates' minutes jointly — top-2 out lifts every remaining player's mean,
bench +5.64 normalized minutes on average. This redistribution is the joint
effect the deterministic control cannot express per-player without re-running
its renormalization on scenario inputs (it does move, but without starter,
cap, or lineup feasibility).

## Limitations (independence and inheritance, stated)

- **Play independence:** bench actives are independent conditional on the
  starter set; there is no injury-cluster, opponent, game-script (blowout /
  garbage time), foul-trouble, or matchup dependence in play probabilities.
- **Conditional-minutes independence:** clipped-normal draws are independent
  across players before projection; the only cross-player dependence in final
  minutes is induced by the fixed team total, caps, minimums and lineup
  construction. Sigma is a single pooled value (no role/level
  heteroskedasticity); the normal shape is quantile-matched only to the #545
  90% residual interval, not an empirical residual distribution.
- **Starter dependence is a sampling design**, not a basketball model:
  systematic PPS sets are more regular than real coaching choices.
- **Lineups are minute-slice feasible, not realistic rotations:** no stint
  durations, substitution patterns, position constraints, foul-outs beyond
  scenario caps, or within-game fatigue. Minutes are whole one-minute units.
- **Overtime is a single Bernoulli period** independent of score closeness
  (no team-total-score OT proxy, per brief); multi-OT occurs only via the
  `fixed_ot_periods` scenario override.
- **Historical-proxy basis:** the evaluated slice inherits #545's proxy pool
  (candidate nonappearance mixes healthy DNPs/inactives/reserves; 624
  outside-pool appearances in the full 2024–25 pool, 7 in the sampled slice,
  are scored via the union denominator but can never be simulated).
- **#545 verdict inheritance:** the 2026 slices fail #545's gates (history
  Brier worse than train base rates; Dec-1 effective n below 200) — "retain
  simple probabilities and wider uncertainty". Sampler inputs built from
  2026 snapshot panels would inherit the base-rate arm and wider intervals;
  nothing here upgrades those inputs. The evaluation above is deliberately
  on the historical slice where #545 retained the history arm.
- Deterministic-control comparisons use the plain #170-style renormalization
  (no caps); in capped scenarios the control can exceed the scenario cap by
  design, which is part of what the sampler adds.

## Reproduction

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
# Real panel slice + scenario fixtures (new /tmp dir; refuses overwrite)
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.models.m12_rotations \
  --output-dir /tmp/bil-567-evidence-v2 \
  --data-root "$ROOT/data" \
  --panel-games 40 --draw-counts 200,1000,5000 --scenario-draws 1000 --seed 567
# Synthetic-only smoke (no data access)
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.models.m12_rotations \
  --output-dir /tmp/bil-567-evidence-synthetic --synthetic-only --scenario-draws 1000
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_rotations.py -q
```

Evidence digests (private artifacts; hashes only published): evidence JSON
`/tmp/bil-567-evidence-v2/evidence.json` SHA-256
`82775ce52d7aabff38876762d8d2f9becbe214a2ed0b19843c7eea05e01477e5`
(supersedes the v1 evidence after the NB3/NB4 hardening repair; see below). History parquet digests and panel provenance are recorded
inside the evidence `panel_info`.

## Hardening repair (PR #599 adversarial review, NB1–NB6)

The Gemini adversarial review approved with no blockers and six non-blocking
items; all six are fixed in the repair commit. The CLI was rerun to a new
evidence directory (`/tmp/bil-567-evidence-v2`, refuse-overwrite preserved);
before/after diffs are limited to the NB3/NB4 knock-ons below — deterministic
controls, MC SEs, coverage90, infeasible/rejection counts and all invariant
results are identical, and the scenario tables above are the v2 numbers.

- **NB2 (systematic PPS boundary):** `_systematic_pps` now filters the
  permutation to `pi > 0` players before building cumulative intervals and
  clamps the bisect position to the last positive-pi interval, so a float64
  ULP boundary (offset rounding to 5.0) can never select a confirmed-out /
  zero-pi player. Deterministic mocked-RNG regression test replicates the
  reviewer scenario (`pi=[1,1,1,1,1−1e−12,0]`, offset `1−1e−16`).
- **NB5 (scenario chaining):** `apply_scenario` unions pre-existing
  `confirmed_out` flags into the out-set; a positive `p_play` override on any
  confirmed-out player (new or inherited) raises `RotationInputError`
  instead of silently resurrecting them. Chained-scenario tests cover
  preservation, resurrection refusal, and zero-override allowance.
- **NB1 (cap pre-check):** `_prepare` now always enforces the regulation cap
  sum (48 slices / 240, with `slices−1` for `P(start)=0` players who can
  never start), and additionally the fixed-OT horizon when
  `fixed_ot_periods` is set — raising `InfeasibleRosterError` pre-draw
  instead of burning `25·n` attempts into infeasible slots. Tests cover the
  reviewer's three scenarios (12×limit-10 under random OT; 6×limit-40 at
  fixed OT=1; `P(start)=0` bench cap making 239 < 240).
- **NB3 (correlation symmetrization):** `_PairSums` now accumulates over
  ordered pairs `i ≠ j` (weight `n−1` per coordinate, product
  `(Σx)²−Σx²`, count `m·n·(n−1)`). Diagnostic values change legitimately:
  simulated −0.0348 → **−0.0568**, realized −0.0286 → **−0.0547** (@5,000);
  pair-observation counts double. All other panel numbers unchanged except
  NB4 knock-ons.
- **NB4 (OT-rate leakage hygiene):** the sampler's OT probability is now
  measured on the strictly-earlier **2023–24 train season**
  (118/2,460 = 0.04797) instead of the 2024–25 evaluation pool
  (120/2,460 = 0.04878). Knock-ons are immaterial and exactly as reviewed:
  sim union MAE @200 7.6254 → **7.6317** (@1,000 7.6350 → 7.6163; @5,000
  7.6215 → 7.6164), marginal MAEs shift ≤0.0007, coverage80 pooled
  0.9048 → 0.9032 @5,000 (coverage90 and both controls identical).
- **NB6 (invariant hardening):** `invariant_violations` now also flags
  negative minutes (any map), starters with `P(start)=0`, elementwise
  `normalized_minutes` vs raw-minutes disagreement, and regulation minutes
  vs first-48 stored lineups. Tests fire each new check on tampered draws.

## Validation

- `tests/test_m12_rotations.py`: 21 synthetic tests — all-fixture invariants
  (240 exact, 5-distinct lineups, opening lineup = starters), OT +25/+50,
  confirmed-out zero and minutes-limit compliance, short roster (8),
  seed reproducibility/sensitivity, algebraic marginal preservation
  (`pi`/`q` identities), marginal reproduction in both modes within frozen
  MC tolerances, absence-conditioning direction (backup minutes rise),
  rejection accounting (reasons sum to rejected attempts; slots succeeded +
  infeasible = requested), typed errors on impossible inputs, deterministic
  control raw vs renormalized, tampered-draw invariant detection (incl. the
  NB6 checks), #545 panel conversion + residual-sigma integration, CLI
  refuse-overwrite, and the NB1/NB2/NB5 regression tests.
- Full suite in the worktree: **2318 passed, 4 skipped** (includes the 21 new
  tests). `ruff check`, `ruff format --check`, `mypy` (strict, `src`) pass.
- Clean-copy import + targeted tests pass with no `data/` directory;
  installed-layout wheel (uv-built wheel installed to a target dir,
  `PYTHONPATH` to the target, no `src/`) import + sampler smoke passes from
  an unrelated cwd. Importing the module performs no filesystem access.
- Real CLI run (above) reproduced the tables in this note; runtime ≈41 s.
