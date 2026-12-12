# Allocate team shots to active players (#558, M12.5.2)

Parent #48. Implementation: `src/bil/models/m12_shot_allocation.py`
(`m12-shot-allocation-issue-558-v1`), tests `tests/test_m12_shot_allocation.py`.
Evidence class: **retrospective proxy development evidence** under
[m12-contract.md](m12-contract.md). It consumes the #557 dated player-line
rows ([m12-player-lines-issue-557.md](m12-player-lines-issue-557.md)) at
identical minutes and pace, team budgets from the #556 count core
([m12-team-issue-556.md](m12-team-issue-556.md)), and daily skills from
#546 ([m12-player-skills-546.md](m12-player-skills-546.md)) through its
`WalkEngine` snapshot API — never the #546 scoring CSV, whose membership is
keyed to realised appearances and would silently drop pool rows.

**Verdict (falsification rule applied).** Retain the neutral baselines.
The share step (vacancy redistribution) loses on every statistic in Gold
pooled and Silver as shipped (Monday-week intervals above zero for points
and the field-goal attempts), and its Poisson score collapses because
scenario-absent players who in fact play are predicted at exactly zero
(21,885 floored predictions in Gold pooled vs 2,208 for neutral shares).
A reviewer post-hoc level-matching diagnostic (below, Coverage) shows
~37% of the shipped Silver *and* Gold share-step points penalty is budget
level bias, not share structure — but the Gold penalty and the Poisson
collapse survive level matching, so the rejection holds overall; Silver
share-step significance specifically is level-dependent (its level-matched
interval includes zero). The conversion step (skills conversion on vacancy
shares) is the only step with any signed support — made threes improve by
~0.003–0.004 MAE with intervals below zero in every set — but made twos
flip sign across seasons, points are unchanged (interval spans zero), and
every effect is far below the contract's 1% practical floor (even under
oracle realised-level scaling, ~7× below it), so baseline (shrunk recent)
conversion is retained overall and no replacement is claimed. Allocation
against the #557 `neutral_309` reference also loses on points as shipped
(+0.136 MAE Gold pooled), and ~92% of that shipped gap is budget level
bias: under feasible pregame (dev-calibrated) scaling the gap is +0.011
[+0.005, +0.018], still positive, so retaining `neutral_309` holds on
pregame-feasible evidence (oracle realised-level scaling would flip the
sign but is not pregame-feasible and is not evidence for adoption). No
double-counted vacated usage (budgets reconcile exactly) and no
realised-participation selection (eligibility is pregame-proxy only) —
the vacancy arm fails on evidence, not on construction.

## Design

- **Objective / anti-masquerade.** Determine whether role-conditioned usage
  improves individual scoring forecasts at the same minutes and pace as the
  neutral player baseline. Slates are #557's dated historical-proxy
  team-games. Every arm on a row uses that row's #39 expected minutes
  (unconditional surface) or #309 conditional minutes (conditional surface)
  and its #557 projected pace; arms differ only in the share step (who gets
  team attempts) and the conversion step (attempts to makes). The scorer
  refuses mixed eligibility/minute bases and duplicate keys, as #557 does.
- **Team budgets (adapter).** The #556 count core `team_line(pace48, rates)`
  needs per-team shooting + event `Rates` that #557 rows do not carry, so
  the #556 API cannot emit per-row budgets at #557 rows unaided. The adapter
  in `budget_rates`/`team_budget` feeds that exact core pregame-only rates
  from strictly earlier box aggregates and evaluates it at each row's #557
  pace (same pace inputs on every arm): shooting = raw prior-season team
  rates (#554 primary definition, league fallback flagged), events =
  trailing-last-10-team-game box proxies (turnovers per estimated
  possession `FGA + 0.44*FTA - ORB + TOV`, FTA/FGA, FT conversion, ORB
  continuation). Separate shooting-foul trips and and-ones are not
  identifiable from box aggregates and are set to zero with an explicit
  flag; the evidence reports the resulting budget levels against realised
  team totals as a scorer-side diagnostic only. No realised team total ever
  enters a budget, which keeps the adapter faithful: budgets are pure
  functions of strictly earlier data and the row's frozen pace.
- **Arms (frozen rules, no fitted coefficients).**
  1. `neutral_baseline`: #557 `neutral_309` unchanged (points and made
     threes; it exposes no attempt/make split, so those statistics are
     unsupported and counted, never imputed).
  2. `neutral_shares_alloc`: team 2PA/3PA/FTA budgets allocated by neutral
     shares — recent (last ten strictly earlier appearances) per-minute
     attempt rates, minutes-weighted on the row's minute basis — converted
     with shrunk recent player conversions (makes + 50 × league rate) /
     (attempts + 50), clipped to [0, 1]. League attempt/conversion fallbacks
     are flagged per player.
  3. `vacancy_redistribute`: shares recomputed over eligible projected
     participants only — proxy play probability ≥ 0.5 (appeared in ≥5 of the
     team's last 10 strictly earlier games) and positive basis minutes.
     All other pool players get exactly zero; their vacated usage is
     redistributed proportionally to remaining players' baseline usage
     weights, exactly once (eligible shares renormalise to the same fixed
     budget; tested). On the conditional surface the eligible set is the
     projected participants; on the proxy surface the same rule is the
     explicitly labelled availability scenario (proxy basis inherited from
     #557, flagged `historical_proxy_recent_team`). No realised
     participation enters eligibility.
  4. `skills_conversion`: vacancy shares, but conversion from the #546
     candidate arm (`candidate_decay_shrunk`, parameters fitted by #546 on
     the 2019/2020 cohorts) `fg2_pct`/`fg3_pct` walk states where the
     channel's dev uncertainty status is supported and the arm is not a
     league fallback. `ft_pct` is held back in #546 dev, so free-throw
     conversion always falls back to baseline with a flag. States are
     requested per origin for the predetermined #557 pool players
     (61,409 pool rows would be silently dropped by joining the #546
     scoring CSV). Pre-2023-07-01 origins carry the provisional-candidate
     flag: the dev-derived status map is retrospective evidence, labelled
     as such, exactly as #546 reports it.
- **Decomposition.** Share-step effect = arm 3 − arm 2; conversion-step
  effect = arm 4 − arm 3; allocation-vs-neutral reference = arm 2 minus
  arm 1 on points / made threes. All on identical matched rows.
- **Samples.** Headline: `historical_proxy_all` (unconditional surface,
  nonappearances scored 0 by the labelled #557 proxy assumption).
  `conditional_on_playing` (conditional surface) is reported separately as
  a diagnostic inheriting #557's realised-participation selection caveat;
  it is never pooled with the headline sample. `eligible_roster` is
  unavailable (no verified dated roster basis in the pins; zero rows,
  reported not imputed).

## Invariants (enforced fail-closed, tested)

- Points = 2·2PM + 3·3PM + FTM per player by construction (tol 1e-9).
- Player attempt sums reconciled to team budgets per type (tol 1e-6) on
  every allocation arm — vacated usage cannot be double-counted.
- Inactive players exactly zero: zero basis minutes on all allocation arms;
  scenario-absent players exactly zero on arms 3–4.
- Makes ≤ attempts (conversions clipped [0, 1]); no negative/nonfinite counts.
- Exposure limits recorded, never silently clipped: 2PA > 1.0/min, 3PA >
  0.9/min, FTA > 1.0/min or FGA > 1.2/min flags the row.
- Future-mutation invariance: allocations and recent profiles at an origin
  are unchanged when later records are appended (tested); the #546 walk is
  monotonic by slate date.

## Coverage (regular season, all sets pooled in the run)

12,300 #557 slates allocated (2,460/season), 0 budget-unavailable, participant
accounting ok; 189,566 allocated rows per minute basis (identical count to
#557), 0 appearance-actual mismatches against the #557 rows. Scenario-absent
players: 51,104 rows (conditional basis); absent-creator slates: 2,288 of
12,300. Trade-first-game pool rows: 24 — structurally near-empty because the
#557 pool requires an appearance in the team's last ten games, so a player's
first game for a new team is outside the pool by construction (counted as an
omitted participant in #557, never back-filled). Exposure-limit violations:
1,204 row-arm flags across both bases, recorded not clipped.
Skills conversion was supported (non-fallback candidate rate) for 187,921
fg2 and 184,672 fg3 rows; ft fell back on all 189,566 rows by the held-back rule
(#546 dev holdback), flagged per row.

Budget levels (adapter diagnostic, scorer-side only; realised totals never
enter budgets): mean budget vs realised per team-game is high by roughly
10% — e.g. Gold pooled 2024–25: 2PA 58.8 vs 51.7 realised, 3PA 38.4 vs 37.6,
FTA 23.6 vs 21.7; 2023–24: 59.4 vs 53.8, 37.6 vs 35.1, 23.9 vs 21.7. Two
documented sources: the #557 pace proxy (~100) sits above realised
possessions, and the adapter's zero separate-trips/and-ones shrinks the
count-core possession cost. At pool level the over-allocation is slightly
larger still: realised pool attempts are only 0.87–0.97 of budget per type
(the pool excludes omitted participants). All allocation arms share the
same budgets, so level bias is common to arms 2–4 — but it is **not**
inert for the decomposition: rescaling attempts changes MAE contrasts
nonlinearly (reviewer post-hoc diagnostic immediately below), so shipped
contrasts must be read together with their level-matched counterparts.
Comparisons of allocation points against `neutral_309` inherit the same
level bias, quantified in the same diagnostic.

### Post-hoc level-matching diagnostic (reviewer, not shipped evidence)

An adversarial reviewer for PR #597 re-scored the shipped allocations under
rescaled budgets with this module's `paired_delta` (2,000 Monday-week
draws, seed 535; shipped evidence used 10,000 draws, seed 535). These are
**post-hoc diagnostics, not shipped evidence and not a revised arm**: no
code, shipped numbers, or verdict inputs change. Two scalings bracket what
a level correction could and could not do:

- *Feasible pregame scaling* — per-type constants calibrated on the dev
  folds only (2PA 0.905, 3PA 0.893, FTA 0.899), i.e. the kind of correction
  a dev-calibrated budget could legitimately apply at a pregame origin.
- *Oracle realised scaling* — levels matched to realised totals per set;
  not computable at any pregame origin, reported only as a bound.

| Contrast (points MAE delta) | Shipped | Feasible pregame scaling | Oracle realised scaling |
| --- | ---: | ---: | ---: |
| Share step, Gold pooled (vacancy − neutral shares) | +0.176 [+0.058, +0.329] | +0.110 [+0.008, +0.242] | — |
| Share step, Silver (vacancy − neutral shares) | +0.198 [+0.032, +0.441] | +0.125 [−0.022, +0.343] | — |
| Neutral shares − `neutral_309`, Gold pooled | +0.136 [+0.124, +0.148] | +0.011 [+0.005, +0.018] | −0.026 |
| Conversion step, points (skills − vacancy) | ≈0 (CI spans 0) | ≈0 | −0.0065 |

Reading: ~37% of the shipped share-step points penalty in both Gold and
Silver is budget level bias. The Gold share-step penalty and the Poisson
collapse (delta ≈ −8.8, essentially unmoved by scaling) survive level
matching, so rejecting vacancy redistribution holds overall — but Silver
share-step significance is level-dependent: its feasible-scaling interval
includes zero, and no Silver-specific rejection claim should be drawn from
the shipped interval alone. ~92% of the shipped neutral-shares vs
`neutral_309` gap is level bias; retaining `neutral_309` rests on the
feasible-pregame scaling (+0.011, still positive), not on the oracle bound
(which would flip the sign but is not pregame-feasible). The conversion
step stays ≈0 under feasible scaling and −0.0065 under oracle scaling —
still ~7× below the 1% practical floor for points (~0.045) — so not
adopting skills conversion holds under either scaling. The obvious next
step (follow-up, not done here) is a **dev-calibrated budget**: calibrate
the adapter's level on the dev folds, freeze the constants, and only then
evaluate — removing level bias by construction instead of diagnosing it
post hoc.

## Results: historical-proxy MAE (unconditional surface, headline)

Neutral-reference reproduction check: points MAE 4.388 and made-threes
0.712 in Gold pooled match #557 exactly, as they must (same rows, same
reference means).

| Set | Stat | Neutral ref | Neutral shares | Vacancy | Skills conv. |
| --- | --- | ---: | ---: | ---: | ---: |
| Gold pooled | points | 4.388 | 4.523 | 4.699 | 4.697 |
| Gold pooled | two_pa | — | 2.077 | 2.171 | 2.171 |
| Gold pooled | three_pa | — | 1.458 | 1.510 | 1.510 |
| Gold pooled | free_throws | — | 1.302 | 1.314 | 1.314 |
| Gold pooled | two_pm | — | 1.304 | 1.339 | 1.341 |
| Gold pooled | three_pm | 0.712 | 0.731 | 0.738 | 0.734 |
| Gold pooled | ft_makes | — | 1.061 | 1.069 | 1.069 |
| Silver 2025–26 | points | 4.604 | 4.747 | 4.945 | 4.947 |
| Silver 2025–26 | two_pa | — | 2.105 | 2.198 | 2.198 |
| Silver 2025–26 | three_pa | — | 1.573 | 1.650 | 1.650 |
| Silver 2025–26 | free_throws | — | 1.417 | 1.432 | 1.432 |
| Silver 2025–26 | two_pm | — | 1.333 | 1.369 | 1.371 |
| Silver 2025–26 | three_pm | 0.745 | 0.780 | 0.792 | 0.789 |
| Silver 2025–26 | ft_makes | — | 1.152 | 1.161 | 1.161 |

Dev folds (2021–22 / 2022–23) show the same ordering: points neutral
4.494 / 4.587, neutral shares 4.624 / 4.739, vacancy 4.852 / 4.932, skills
4.849 / 4.919 (neutral scores there are diagnostic only, per #557's clock).

## Paired decomposition (proxy sample, Monday-week 95%, 10,000 draws, seed 535)

- **Share step — vacancy − neutral shares:** worse everywhere it resolves
  as shipped. Gold pooled points +0.176 [+0.058, +0.329], two_pa +0.094
  [+0.037, +0.167], three_pa +0.052 [+0.014, +0.100]; Silver points +0.198
  [+0.032, +0.441], two_pa +0.093 [+0.017, +0.203]. Made-threes and
  free-throw-makes MAE intervals span zero but their Poisson deltas are
  strongly negative (Gold points −8.89 [−10.54, −7.48]) because 21,885 Gold
  scenario-absent predictions are floored zeros for players who did play
  (neutral shares: 2,208 floored). Level caveat (reviewer post-hoc, see
  Coverage): ~37% of the points penalty in both sets is budget level bias;
  under feasible pregame scaling Gold stays positive (+0.110
  [+0.008, +0.242]) and the Poisson delta is unmoved (≈ −8.8), while the
  Silver interval becomes [−0.022, +0.343] — **Silver share-step
  significance is level-dependent**, and the rejection rests on Gold plus
  the Poisson collapse, not on Silver MAE alone. **Rejected** as a
  universal forecast: the proxy scenario is not availability evidence, and
  on realised participation it zeroes rotation players in most slates.
  Retain neutral shares within the allocation family.
- **Conversion step — skills − vacancy:** attempts identical by
  construction (delta exactly 0, a reconciliation sanity check). Made
  threes improve consistently: Gold −0.0037 [−0.0049, −0.0026], Silver
  −0.0031 [−0.0050, −0.0015], dev folds −0.0010 / −0.0033 (2021–22 spans
  zero). Made twos are inconsistent: −0.0037 / −0.0059 in the dev folds but
  +0.0021 [+0.0005, +0.0037] Gold pooled and +0.0046 in 2024–25. Points
  delta ≈ 0 with intervals spanning zero in both Gold (−0.0026) and Silver
  (+0.0019), and ≈0 under the reviewer's feasible-pregame level scaling
  (oracle realised scaling: −0.0065 points, still ~7× below the 1% floor).
  **Not adopted**: the only supported sub-effect (made threes, ≤0.004 MAE)
  is ≪1% and does not survive into points; baseline conversion is retained
  per statistic, with skills three-point conversion recorded as a possible
  future component, not a replacement.
- **Allocation vs neutral reference — neutral shares − neutral_309:**
  points +0.136 [+0.124, +0.148] Gold pooled (+0.143 Silver), made threes
  +0.019 [+0.017, +0.021] as shipped. The allocation family does not beat
  the frozen #557 neutral baseline on the stats it exposes. Most of the
  shipped gap is budget level, not share structure: under the reviewer's
  feasible-pregame (dev-calibrated) scaling the Gold points gap falls to
  +0.011 [+0.005, +0.018] (~92% level bias) — still positive, so retention
  holds on pregame-feasible evidence. Oracle realised-level scaling would
  put the gap at −0.026, but oracle levels are not computable pregame and
  cannot support adoption. **Retain `neutral_309`**, resting on the
  feasible scaling.

Conditional-on-playing (diagnostic separately, selection caveat inherited):
points MAE Gold pooled neutral 4.675, neutral shares 4.860, vacancy 5.117,
skills 5.108; Silver 4.667 / 4.852 / 5.209 / 5.209. Same ordering.

## Slices (proxy points MAE, Gold pooled / Silver)

- **Role proxy:** vacancy hurts starters most (Gold 7.612 vs neutral shares
  7.117; neutral ref 6.844) and barely moves bench (3.319 vs 3.294).
- **Absent creator:** in slates where the top usage-rate player is
  scenario-absent, vacancy is much worse (Gold 5.106 vs 4.578; Silver
  5.482 vs 4.930) — the scenario creator usually plays, so zeroing and
  redistributing his usage is actively harmful even in the slice built for
  it.
- **Low minute (<10 basis minutes):** the one slice where vacancy helps
  points (Gold 2.013 vs 2.177; Silver 2.391 vs 2.553), because most
  low-minute scenario-absent players truly score zero under the proxy
  assumption; minutes ≥10 pay for it (6.444 vs 6.047 Gold). Net headline
  effect stays negative.
- **Trade:** n=14 Gold pooled / 10 Silver rows (see Coverage) — reported
  with counts, no conclusion drawn.

## Limitations

- Budget adapter level bias (~10% high vs realised team attempts, more at
  pool level: 0.87–0.97 of budget per type, quantified above): separate
  trips/and-ones are box-unidentifiable and set to zero, and the #557 pace
  proxy feeds the count core unchanged. Sharing one budget across arms 2–4
  does **not** neutralise this bias for MAE contrasts — the reviewer's
  post-hoc level matching moves the Silver share-step interval across zero
  and erases ~92% of the shipped gap to `neutral_309` (Coverage). Obvious
  next step: a dev-calibrated budget (adapter level calibrated on the dev
  folds, frozen before evaluation), or a #555-rate budget source at the
  #557 pace; either must be fixed pregame, never oracle-scaled on realised
  levels.
- Vacancy eligibility is a labelled proxy scenario, not availability
  evidence: no verified roster/injury source exists in the pins (same
  limitation as #546/#557). The arm answers "does this frozen proxy deserve
  adoption" (no), not "would true vacancy redistribution help" (untestable
  here without dated availability).
- Skills statuses are the #546 dev-derived map applied retrospectively
  (labelled development evidence); pre-2023-07-01 origins are flagged
  provisional. `ft_pct` conversion is never skills-based (dev holdback);
  the FT channels therefore cannot show a conversion-step effect.
- Proxy pool only: nonappearance zeros are the labelled #557 assumption;
  omitted participants (including first-game-after-trade players) are
  counted, not forecast. Poisson scores are the #557 diagnostic (variance =
  mean); the vacancy arm's floored zeros make its count score a statement
  about scenario zeros, reported with floored counts.
- #589 (skills CSV fixes) is parallel work in another worktree; this module
  deliberately consumes #546 only through the frozen `WalkEngine` /
  `fit_params` API, so no pregame CSV bytes are consumed either way.

## Export for #559

`shot-allocation.csv.gz` (189,566 rows, 81 columns; pregame fields only — no
actuals) carries keys, eligibility basis, proxy play probability, both
minute bases, pace, team budgets, slice labels, fallback/skills flags, the
neutral clock fields, and conditional + unconditional means for all four
arms × seven statistics. Consumers must filter on `eligibility_basis` and
must not pool the two minute-basis surfaces; the scorer enforces this.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src PATH="$ROOT/.venv/bin:$PATH" OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
OUT=$(mktemp -d)
python -m pytest tests/test_m12_shot_allocation.py -q
python -m bil.models.m12_shot_allocation --data-root "$ROOT/data" \
  --output "$OUT/evidence.json" --forecasts-csv "$OUT/shot-allocation.csv.gz"
ruff check . && ruff format --check .
mypy src
```

Reference run (2 threads, outputs outside the repo at
`/private/tmp/bil558-run/`): evidence runtime 86.9 s in the JSON; all
`BOX_PINS` digests verified by the #557/#309 loaders and recorded in the
evidence; fitted skills parameters match #546 (`fg2_pct` 365d/k=50,
`fg3_pct` no-decay/k=200, `ft_pct` 365d/k=10). Focused tests: 13 passed in
`tests/test_m12_shot_allocation.py`.
