# Coaching tendencies for pace, three-point share and minutes (#562, M12.6.2)

Parent #48. Implementation: `src/bil/models/m12_coach_tendencies.py`
(`m12-coach-tendencies-issue-562-v1`), tests
`tests/test_m12_coach_tendencies.py`. Evidence class:
**retrospective_date_proxy** development evidence on pinned artifacts.
The boxes carry final game dates, not witnessed pregame revision clocks,
so nothing here is a prospective forecast claim and no games are enrolled.
Contract: [m12-contract.md](m12-contract.md) (#535). Pace builds on the
frozen #553 candidate ([m12-pace-forecast.md](m12-pace-forecast.md),
read-only here); the coach ledger is #524's
([game-context-coaching-pilot.md](game-context-coaching-pilot.md)).

**Verdict (falsification rule applied).** A coach's earlier tendency,
measured strictly outside the current team-season, does **not** improve
any of the three dated forecasts. Drop the coach term: it adds no
incremental value over the candidate it modifies, and that candidate
itself trails simple rolling pace (a pre-existing #553 result, not a
coach effect — see below).

| Target | Primary control | Coach − control ΔMAE (pooled eval, Monday-week 95%) | Verdict |
| --- | --- | --- | --- |
| Pace (per 48) | #553 candidate (same inputs, no coach) | −0.001 [−0.005, +0.003] (Gold pooled; pooled MAE coach 3.2254 vs candidate 3.2259) | null (neutral) |
| 3P share (points) | same construction, no coach | +0.002 [−0.004, +0.009] (n=12,300 team-games) | null |
| Bench proxy share | `project_minutes` bench share | +0.00007 [−0.00004, +0.00018] (n=9,840 team-games) | null |

Attribution of the pace gap vs rolling, for audit: pooled eval MAE is
coach 3.2254 / candidate 3.2259 / `rolling_team` 3.2013 (n=5,519), so
coach−rolling +0.024 [+0.004, +0.044] is inherited almost entirely from
the frozen #553 candidate's own deficit vs rolling (recorded in
[m12-pace-forecast.md](m12-pace-forecast.md): candidate−rolling
+0.01…+0.04 in every set), not from the coach term. The acceptance
criterion's primary test of the term is coach vs candidate — the same
inputs without coach features — and that contrast is null in every set
(Gold pooled −0.001 [−0.005, +0.003]). In the stable slice the three-way
MAEs are coach 3.22973 / candidate 3.23013 / rolling 3.20143 (n=5,036):
the coach term is slightly *better* than candidate there (−0.0004),
while essentially the whole gap to rolling (+0.028 [+0.009, +0.048],
coach−rolling) is the candidate's own. In the slices where a leave-out
coach prior could bite — midseason changes and interim assignments —
the samples are tiny and every pace interval covers zero (3P share
intervals are positive). No margin claim is made (out of scope; the
prior margin test was inconclusive), and there is no universal coach
bonus: the term is a shrunk deviation that is exactly zero without
leave-out history.

## Units, targets and clock

- **Clock:** strictly earlier played dates only, and appointments public
  before the game date (`known_on < game_date`, #524's `pregame_coach`).
  `game_night_coach` is never used as a feature. Same-day changes and
  absences first reported on the game date keep the outgoing/appointed
  coach (fixture-tested at the runner level by poisoning future records).
- **Pace:** the shared both-admitted #552 target of #553 (regular `002`
  only, mean true possessions per 48). Coach arm = the frozen #553
  candidate with only its prior centre coach-blended. The primary test
  of the coach *term* is coach vs that candidate (same inputs without
  coach features, per the acceptance criteria); coach vs `rolling_team`
  is secondary context and inherits the candidate's pre-existing #553
  deficit vs rolling.
- **Three-point share:** per team-game `100 * fg3a / fga` from the #552
  box rows, each against its own contemporaneous league component.
- **Minutes / bench proxy:** per team-game bench share
  `1 − top5 minutes share` of `oracle_minutes` / `project_minutes`
  (240-scaled, including overtime games). This is a **proxy**: `Appearance`
  rows carry no starter flag, so "starter workload" is the top-5 share
  and "bench depth" its complement. The control is `project_minutes`
  (last-10 strictly-earlier appearances, 240-rescaled, from
  `bil.models.team_outcomes`); the coach arm moves only the aggregate
  share. Player-level redistribution is **not** implemented: the
  aggregate arm shows no signal, so by the frozen rule there is nothing
  to redistribute (the evidence JSON records this explicitly). Scored as
  bench-share MAE (starter-share MAE is its exact negation); the
  control's player-level minutes MAE vs oracle is **7.15 minutes** —
  the meaningful bar, given #240's finding that naive rolling rotations
  already hurt downstream skill NLL by +0.198.

## The coach term (frozen rule, not tuned on outcomes)

- Ledger consumed directly: `docs/research/game-context-coach-appointments.json`
  verified fail-closed against SHA-256
  `6f1044da…2e3b` (re-verified current), then `load_coaches`/`pregame_coach`.
  The stale local v4 parquet (built against an older appointments hash) is
  not used.
- **Leave-current-team-season-out deviation:** for the pregame coach of
  team *T* in season *S*, take that coach's strictly-earlier team-games
  with `(team, season) ≠ (T, S)`, deviation = value − contemporaneous
  league component of that game (the #553 handoff component for pace).
  Shrunk: `coach_dev = n/(n+K_COACH) · mean_dev`, `K_COACH = 10`
  pseudo-games. Unknown or thin histories shrink to zero.
- **Blend:** into the prior centre where `m12_pace._raw_tendency` puts the
  carried team prior — `league + 0.5·team_prior_dev` becomes
  `league + (1−w)·(0.5·team_prior_dev) + w·coach_dev` with
  `COACH_MIX_WEIGHT = 0.5` when coach history exists, unchanged otherwise.
  The centre's weight decays with current-season games (STD shrinkage at
  8 pseudo-games), so the term matters at onsets/changes and fades within
  a tenure. For minutes the same shrunk deviation is added to the
  `project_minutes` aggregate share decayed by that prior weight.
- **Fallbacks (flagged per row, never imputed):** pregame coach unknown
  (`coach:unknown_pregame`), acting stand-in (`coach:acting_fallback`),
  null coach ID (`coach:null_id_fallback`), or no leave-out history
  (`coach:no_leave_out_history`) all reproduce the no-coach control
  exactly. In the eval window acting rows are rare (29 team-occurrences
  across 6,150 pace games) and null-ID rows are 28 team-games (2023-24,
  Ollie/BKN); unknown pregame coach never occurs (the ledger covers every
  eval team-game pregame).

## Results (10,000-draw Monday-week paired intervals, seed 535)

### Pace — coach vs candidate (primary test of the term) and vs rolling (inherited #553 context)

| Set | Scored | Coach MAE | Rolling | Candidate | vs rolling Δ [95%] | vs candidate Δ [95%] |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| 2021-22 (dev) | 1,113 | 3.145 | 3.126 | 3.145 | +0.018 [−0.027, +0.063] | −0.001 [−0.004, +0.003] |
| 2022-23 (dev) | 1,099 | 3.238 | 3.227 | 3.238 | +0.011 [−0.010, +0.031] | +0.000 [−0.005, +0.006] |
| 2023-24 Gold | 1,122 | 3.096 | 3.050 | 3.093 | +0.046 [−0.014, +0.102] | +0.003 [−0.000, +0.008] |
| 2024-25 Gold | 1,082 | 3.243 | 3.238 | 3.248 | +0.005 [−0.030, +0.040] | −0.005 [−0.013, +0.001] |
| Gold pooled | 2,204 | 3.168 | 3.142 | 3.169 | +0.026 [−0.009, +0.061] | −0.001 [−0.005, +0.003] |
| 2025-26 Silver | 1,103 | 3.408 | 3.369 | 3.409 | +0.039 [−0.007, +0.084] | −0.001 [−0.005, +0.003] |

Replication check: with the coach term disabled this module's pace sweep
reproduces the frozen #553 candidate to max |Δ| 2×10⁻¹³ over all 6,150
eval games, so the vs-candidate contrast isolates the coach term. Mean
|coach − candidate| is only 0.053 possessions — the term is small, and
even so it does not help.

### Three-point share — coach vs no-coach control

| Set | n (team-games) | Coach MAE | Control MAE | Δ [95%] |
| --- | ---: | ---: | ---: | --- |
| 2021-22 (dev) | 2,460 | 5.159 | 5.149 | +0.010 [−0.001, +0.021] |
| 2022-23 (dev) | 2,460 | 5.313 | 5.300 | +0.013 [+0.004, +0.022] |
| 2023-24 Gold | 2,460 | 5.111 | 5.106 | +0.004 [−0.011, +0.021] |
| 2024-25 Gold | 2,460 | 5.156 | 5.170 | −0.014 [−0.032, +0.001] |
| Gold pooled | 4,920 | 5.133 | 5.138 | −0.005 [−0.017, +0.007] |
| 2025-26 Silver | 2,460 | 5.148 | 5.150 | −0.001 [−0.019, +0.012] |

### Minutes bench proxy — coach vs project_minutes control

| Set | n (team-games) | Coach MAE | Control MAE | Δ [95%] |
| --- | ---: | ---: | ---: | --- |
| 2021-22 (dev) | 2,460 | 0.07920 | 0.07917 | +0.00004 [−0.00010, +0.00017] |
| 2022-23 (dev) | 2,460 | 0.07364 | 0.07336 | +0.00028 [+0.00014, +0.00044] |
| 2023-24 Gold | 2,460 | 0.07344 | 0.07331 | +0.00012 [−0.00016, +0.00046] |
| 2024-25 Gold | 2,460 | 0.07512 | 0.07528 | −0.00016 [−0.00035, +0.00007] |
| Gold pooled | 4,920 | 0.07428 | 0.07430 | −0.00002 [−0.00020, +0.00019] |

2025-26 is excluded from the minutes arm: no pinned player log exists
for that season (recorded in the evidence, not faked). 2021-22 box
availability was verified first via the pinned `checked_logs` snapshot
(27,930 appearances / 1,317 games); 2020-21 is loaded as history only
(24,918 appearances).

### Slices (pooled eval; pregame columns only)

Slice per team-game from the pregame appointment: `interim` (ledger
interim flag or acting), else `midseason_change` (midseason appointment
with tenure ≤ 30 days — the #524 validate boundary), else `stable`;
game-level pace slices take the interim>dominant priority across both
teams. Δ is coach − control.

| Target | Slice | n | Coach MAE | Control MAE | Δ [95%] |
| --- | --- | ---: | ---: | ---: | --- |
| Pace | stable | 5,036 | 3.230 | 3.201 (rolling) | +0.028 [+0.009, +0.048] |
| Pace | midseason_change | 24 | 2.899 | 2.840 | +0.060 [−0.153, +0.316] |
| Pace | interim | 459 | 3.195 | 3.219 | −0.023 [−0.089, +0.045] |
| 3P share | stable | 11,755 | 5.182 | 5.180 | +0.002 [−0.005, +0.008] |
| 3P share | midseason_change | 28 | 4.890 | 4.814 | +0.076 [+0.027, +0.125] |
| 3P share | interim | 517 | 5.097 | 5.078 | +0.019 [+0.002, +0.037] |
| Bench proxy | stable | 9,449 | 0.07521 | 0.07514 | +0.00008 [−0.00004, +0.00019] |
| Bench proxy | midseason_change | 28 | 0.0583 | 0.0586 | −0.00033 [−0.00093, +0.00019] |
| Bench proxy | interim | 363 | 0.08033 | 0.08033 | +0.00000 [0.00000, +0.00002] |

For pace rows the Δ column above is coach − `rolling_team` (secondary
context). The primary coach-vs-candidate slice contrast is auditable
from the three-way MAEs: stable coach 3.22973 vs candidate 3.23013
(Δ −0.0004, null) vs rolling 3.20143; pooled coach 3.2254 vs candidate
3.2259 vs rolling 3.2013. The coach−rolling gaps in the pace rows are
the #553 candidate's own deficit, not a coach-term effect.

The `unknown` slice is empty in the eval window (the ledger names a
pregame coach for every eval team-game). Note the interim slice here is
the *ledger* interim flag (appointed interims included, n=459 pace
games), not only acting stand-ins: acting rows are far rarer (29
team-occurrences in eval pace games; 129 pregame-acting team-games
all-history per #524). Conclusions about acting coaches specifically
are therefore restricted to near-zero information — in those rows the
coach feature is off by construction and the delta is ~0 mechanically.

## Confounding: coach vs team

The central threat is that "coach deviation" estimated outside the
current team-season partly re-measures the team. Two channels:

1. **Same-team prior seasons are in the leave-out history.** A stable
   coach's leave-out deviation includes his own franchise's previous
   seasons, so blending it into the prior centre re-weights the carried
   team prior deviation rather than adding new coach information. Any
   stable-tenure association of that construction would be a joint
   team+coach association, never an isolated coach effect, so this
   caveat stands as a design limitation. Empirically there is no stable
   association to attribute: coach vs candidate (same inputs minus the
   term) in the stable slice is null (MAE 3.22973 vs 3.23013, Δ −0.0004).
   The coach−rolling gap in that slice (+0.028) is the frozen #553
   candidate's own deficit vs rolling, inherited unchanged.
2. **Midseason/interim slices are too small to separate.** 24 pace games
   / 28 team-games for new midseason coaches in five seasons; intervals
   are wide (pace ±0.23) and, for 3P share, exclude zero in the worse
   direction, but on n=28 with roster/schedule changes uncontrolled.
   These slices cannot support a coach-effect claim either way.

A within-tenure-only association (e.g. describing a coach's teams' pace
while he is there) would be joint team+coach+roster, not a coach effect.
Nothing in this study separates those, so no coach effect is claimed.

Roster turnover (minutes arm): mean share of projected minutes from
players new to the team-season is 1.22%, mean `roster_drops` 0.16 per
team-game (1,590 total) — turnover is low in this control, so the
minutes null is not explained by roster churn swamping the signal.

## Coverage accounting

Predictions are issued for every scheduled eval game (pace: 1,230/season;
3P/minutes: 2,460 team-games/season) with per-row fallback flags; all
arms share identical keys. Scored pace coverage is 88.0–91.2% by season
(the #552 both-admitted gate, as in #553) — below the contract's 95%
adoption gate, so even a positive result would have been diagnostic
only. 3P-share and minutes coverage are 100% of their box universes.
Coach history is present for most rows (≈2,000–2,300 of 2,460 team-games
per season for 3P share; 1,705–2,294 on the pace side per team), so the
nulls are not an absence-of-history artifact.

## Fixtures

`tests/test_m12_coach_tendencies.py` (14 tests): hand-computed
leave-team-season-out shrinkage; blended prior centre; identical keys
with no-history fallback reproducing the control exactly (all three
arms); exact parity with the frozen #553 candidate when the coach term
is off; same-day successor masking; post-cutoff absence masking; future
appointment/target poisoning invariance at the runner level; top-5/bench
240-scaling on a one-OT fixture; tenure-30 slice boundary; pinned-ledger
hash fail-closed; installed-layout import with no filesystem access
(temp site-packages copy, neutral cwd).

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_coach_tendencies.py -q
"$ROOT/.venv/bin/ruff" check .
"$ROOT/.venv/bin/ruff" format --check .
PYTHONPATH=src "$ROOT/.venv/bin/mypy" src/bil/models/m12_coach_tendencies.py
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.models.m12_coach_tendencies \
  --data-root "$ROOT/data" \
  --coaches docs/research/game-context-coach-appointments.json \
  --output /tmp/m12-coach562/evidence.json \
  --predictions-csv /tmp/m12-coach562/predictions.csv
```

Full run: ≈29 s wall (10,000 draws), output outside the repository;
the CLI refuses overwrites and outputs inside the working tree, and
verifies every pinned input digest before use.

## Limitations

- All evidence is `retrospective_date_proxy`: final box dates and a
  retrospectively researched appointment ledger, no witnessed pregame
  clocks. The ledger's absence coverage is a lower bound (#524).
- Bench depth is a top-5-share proxy (no starter flag on `Appearance`);
  a true starter/bench split needs a starter-flagged source.
- Minutes coach history starts only with the 2020-21 pinned player log,
  so 2021-22 onsets lean on one prior season; 2025-26 has no pinned
  player log and is excluded from the minutes arm.
- Midseason (n=24–28) and acting-coach (29 occurrences) slices are tiny;
  their intervals are correspondingly wide and conclusions restricted.
- Leave-out coach deviations include same-team prior seasons, so any
  stable-tenure association of this construction is a joint team+coach
  association, never an isolated coach effect (empirically the
  coach-vs-candidate stable delta is null: MAE 3.22973 vs 3.23013).
- The 3P-share target uses all box rows with valid `fg3a/fga` (it needs
  no PBP possession denominator), unlike the pace target's both-admitted
  gate; coverage is reported separately above.
- Constants (`K_COACH=10`, mix 0.5, tenure-30 boundary) were frozen in
  code before scoring within this run, mirroring #553/#524 choices; no
  independent preregistration timestamp exists.
