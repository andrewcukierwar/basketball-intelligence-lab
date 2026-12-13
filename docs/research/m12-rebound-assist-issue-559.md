# Allocate rebounds, assists and turnovers from team opportunities (#559, M12.5.3)

Parent #48. Implementation: `src/bil/models/m12_rebound_assist.py`
(`m12-rebound-assist-issue-559-v1`), tests
`tests/test_m12_rebound_assist.py`. Evidence class: **retrospective proxy
development evidence** under [m12-contract.md](m12-contract.md). It consumes
the #557 dated player-line rows ([m12-player-lines-issue-557.md](m12-player-lines-issue-557.md))
at identical minutes and pace, projected makes and attempt budgets from the
#558 allocation study ([m12-shot-allocation-issue-558.md](m12-shot-allocation-issue-558.md)),
team budgets from the #556 count core
([m12-team-issue-556.md](m12-team-issue-556.md)), and the #555 event-channel
definitions ([m12-events.md](m12-events.md)) in box-proxy form (below).

**Verdict (falsification rule applied, per statistic).** Retain the direct
recent-rate baselines for rebounds and assists, and do not adopt the role
variant anywhere. Opportunity allocation loses on rebounds MAE (Gold pooled
+0.048 [+0.045, +0.051], Silver +0.065) and on assists MAE (Gold +0.040
[+0.038, +0.043], Silver +0.037), both intervals wholly above zero: the
**opportunity/level step** (budget-scaled neutral minus neutral baseline)
accounts for essentially all of the rebounds loss (+0.049 Gold) and most of
the assists loss (+0.034), because the projected FG-makes and rebound
budgets run ~8–11% above realised totals (Coverage), exactly the level-bias
pattern documented for #558. The share step at fixed level (per-opportunity
rates and teammate-make conditioning versus neutral shares) is roughly
MAE-neutral for rebounds (−0.001, interval spans zero) and small for
turnovers (−0.0006), worse for assists (+0.007), while improving the Poisson
diagnostic for every statistic (+0.02 to +0.07); the shipped rejection
therefore rests on MAE at shipped pregame budget levels, and a
dev-calibrated budget level (the #558 follow-up) is the obvious next step,
not evidence for adoption now. Turnovers are the one near-win: opportunity
allocation beats the recent per-minute baseline by −0.0018 MAE Gold
[−0.0028, −0.0009] and −0.0046 Silver [−0.0056, −0.0036] (Poisson +0.048 /
+0.046), but that is ≤0.6% relative — well below the contract's 1%
practical floor — so it is recorded as a possible component, not adopted as
a replacement. The role-change variant is rejected on every statistic it
touches: its Poisson score collapses (assists −0.70 Gold, turnovers −0.32)
because scenario-absent creators who in fact play are predicted at exactly
zero (6,673 floored Gold predictions vs 1,950 for the opportunity arm),
replicating #558's vacancy failure. No impossible counts occur anywhere:
every allocation arm reconciles to its budget with explicit team/residual
categories (invariants below), so integration is blocked by evidence, not
by construction.

## STEP-0 API map (what was reused, verified in code and pins)

- **#558 (`m12_shot_allocation.py`).** `build_allocations` returns
  `AllocationRow`s whose `counts_by_arm["neutral_shares_alloc"]` gives
  per-player 2PM+3PM makes (indices 3+4) on both minute bases — the
  `makes_proj` used here for teammate makes. This module calls #558's pure
  `allocate_slate` core directly (with dummy skills) instead of the full
  #558 sweep, so makes are identical by construction without the #546 walk.
  `team_budget(pace48, prior_team, prior_league, trailing)` returns a
  `TeamBudget` whose `core` (`TeamLine`, #556) carries possessions (=pace),
  `turnovers`, `fga`, `made_twos`, `made_threes`, `free_throws`,
  `made_free_throws`, `reboundable_misses` and `offensive_rebounds` — the
  projected team opportunities. `recent_attempt_profile` supplies the
  attempt/conversion profile for the makes step. #558 rows carry no
  rebound/assist/turnover forecasts, so those are built here.
- **#557 (`m12_player_lines.py`).** `ForecastRow` gives, per pool row,
  conditional and #39 expected minutes, projected pace,
  `p_play_historical_proxy`, and conditional/unconditional means for
  `recent_per_minute` over (points, rebounds, assists, threes) — used here
  verbatim for the baseline rebounds/assists. #557 has **no turnover arm**
  and no oreb/dreb split; those baseline counts use the identical last-ten
  per-minute construction (per-36 × minutes/36 × pace/100) on appearance
  counts. Actuals in #557 are `oreb+dreb` (both must be known) and `ast`;
  this module cross-checks both against the appearance loader (0 mismatches
  in the run) and adds `oreb`, `dreb`, `tov` actuals from the same loader.
- **Box semantics in the pins (verified on 2024–25 `BOX_PINS` logs).**
  Credited team rebounds equal the player sums exactly
  (`reb = oreb + dreb`, 0 differing team-games); player assist sums equal
  team assists; player FGM sums equal team FGM. Two real non-player
  categories exist in the team logs: `team_oreb` (offensive team rebounds,
  mean 2.68/team-game in 2024–25) and team turnovers above the player sum
  (mean +0.80/team-game — team violations/dead-ball turnovers). There is
  **no defensive team-rebound column** in the pinned team logs, so defensive
  team rebounds are identified only inside the model residual (see
  Limitations). Player `Appearance` rows carry credited `oreb/dreb/ast/tov`
  only.
- **#555/#556.** `expected_event_counts` needs pilot `EventForecast`s and
  true possessions, neither available at #557 slates; the turnover budget
  therefore uses the same form (`tov_rate × possessions`) with the trailing
  team-log total-TOV rate per estimated possession (box proxy, #556 pace).
  #556 `team_line` is consumed only through #558's `team_budget` adapter.

## Design

- **Objective / anti-masquerade.** Determine whether opportunity-based
  forecasts improve rebound, assist and turnover predictions over recent
  player rates at the same minutes and pace. Slates are #557's dated
  historical-proxy team-games; every arm uses the row's #39 expected
  minutes (unconditional surface) or #309 conditional minutes (conditional
  surface), its #557 pace, and the same #558 projected makes. Realised
  same-game opportunities never enter any pregame feature; realised totals
  appear only in scorer-side budget diagnostics.
- **Budgets (pregame only, frozen).** Attempt/make budgets are the #558
  adapter budgets verbatim. Rebound opportunities are the projected
  missed-FG + missed-FT box proxy (the #558 trailing denominator) for the
  own slate (offensive) and the opponent slate (defensive). The OREB total
  is proxy × (core continuation + trailing `team_oreb` rate from pinned
  team logs), capped at the proxy; the DREB total is the opponent proxy
  minus the opponent's OREB total. The TOV total is pace × trailing
  team-log total-TOV per estimated possession. The assist allocable budget
  is projected FG makes × trailing team assisted share (team assists /
  team FG makes over the last ten strictly earlier team games, shrunk 100
  pseudo-makes toward the expanding league share, league fallback flagged).
- **Arms (frozen rules, no fitted coefficients).**
  1. `neutral_baseline`: #557 `recent_per_minute` rebounds/assists and the
     identical per-minute construction for oreb/dreb/turnovers.
  2. `budget_scaled_neutral`: neutral counts rescaled per statistic to the
     opportunity arm's player sums (assists capped at teammate makes, no
     redistribution) — isolates the opportunity/level step.
  3. `opportunity_alloc` (candidate): oreb/dreb from shrunk per-opportunity
     rates (counts per opportunity faced over the last ten strictly earlier
     appearances; faced = team proxy opportunities × minutes/48; 50
     pseudo-opportunities toward the expanding league rate) × projected
     opportunities faced; turnovers from shrunk per-possession rates
     (50 pseudo-possessions) × projected player possessions
     (minutes/48 × pace); assists from shrunk assists per teammate make
     faced (50 pseudo-opportunities) × projected teammate makes faced,
     capped at projected teammate makes. Raw predictions above a total
     budget are scaled down proportionally (flagged); shortfalls go to the
     explicit team categories/residual.
  4. `role_change_alloc` (separate labelled variant): when the primary
     creator (highest recent ast+tov per minute; scenario definition as in
     #558 — projected participants have proxy play probability ≥ 0.5) is
     scenario-absent, assist/turnover player totals are redistributed over
     the remaining projected participants by opportunity raw weights
     (assists teammate-make capped, water-filled) at the opportunity arm's
     player totals, except where caps bind; rebounds unchanged; absent
     creator gets exactly zero ast/tov. Otherwise identical to arm 3.
- **Decomposition.** Level step = arm 2 − arm 1; share step = arm 3 − arm 2;
  role step = arm 4 − arm 3; total = arm 3 − arm 1. All on identical
  matched rows, Monday-week paired intervals (10,000 draws, seed 535).
- **Samples.** Headline `historical_proxy_all` (unconditional surface);
  `conditional_on_playing` diagnostic separately (selection caveat
  inherited); `eligible_roster` unavailable (no verified dated roster).

## Invariants (enforced fail-closed, tested)

- Player oreb/dreb sums + team categories = oreb/dreb totals; turnover sum
  + team category = TOV total; assist sum + residual = assisted allocable
  budget (tolerance 1e-6) on every allocation arm.
- Rebounds = oreb + dreb; assists ≤ teammate projected makes (and ≤ total
  makes); rebounds ≤ total projected opportunities; nonnegative/finite.
- Zero-minute players exactly zero on all allocation arms; scenario-absent
  creator exactly zero ast/tov on the role arm; no-eligible-assister slates
  (all assist rates zero or no teammate makes) give assists exactly zero
  with the residual absorbing the allocable budget (flagged).
- Future-mutation invariance of profiles and allocations (tested).

## Coverage (regular season, pooled run)

12,300 #557 slates allocated (2,460/season), 0 budget-unavailable, 0
opponent-budget-unavailable, participant accounting ok; 189,566 rows per
minute basis; 0 appearance-actual mismatches against #557. Absent-creator
slates (scenario definition): 2,549 of 12,300 on the conditional count.
Scenario-absent pool players: 51,104 rows. Trade-first-game rows: 24 total
(14 Gold pooled / 10 Silver in the headline slices) — structurally
near-empty as in #558, because the #557 pool requires a recent appearance
for the team. Mean team categories per slate-basis (opportunity arm):
oreb team 3.85, dreb team 6.60, tov team 0.95, assist residual 0.07 —
against realised 2024–25 means of team_oreb 2.68 and team (non-player) TOV
0.80; the dreb category also absorbs proxy overcount (Limitations). Raw
predictions exceeded their budgets and were scaled down in, per
conditional-surface player row, 99.8% of rows for assists, 95.7% for
turnovers, 77.1% for dreb and 50.7% for oreb — i.e. on the conditional
surface the arms operate largely as budget-renormalised shares, as the
reconciliation rule intends.

Budget levels (scorer-side diagnostic; realised totals never enter
budgets), Gold pooled means: FG makes budget 46.1 vs 41.9 realised (+10%),
OREB total 14.5 vs 13.5 credited+team (+8%), DREB total 41.6 vs 38.4
credited-model actual (+8%; credited player DREB itself is ~33, the rest
being the team/dead-ball residual), TOV total 14.0 vs 14.0 (+0.2%). Silver:
FG makes +9%, OREB total +11%, DREB total +11%, TOV +0.5%. The TOV budget
is level-calibrated because its rate is trailing team-log based; the
others inherit the #558 adapter's ~10% attempt/make level bias (pace proxy
plus zero separate trips/and-ones).

## Results: historical-proxy MAE (unconditional surface, headline)

| Set | Stat | Neutral (recent/min) | Budget-scaled | Opportunity | Role change |
| --- | --- | ---: | ---: | ---: | ---: |
| Gold pooled | oreb | 0.680 | 0.693 | 0.694 | 0.694 |
| Gold pooled | dreb | 1.435 | 1.477 | 1.474 | 1.474 |
| Gold pooled | rebounds | 1.804 | 1.853 | 1.852 | 1.852 |
| Gold pooled | assists | 1.201 | 1.234 | 1.241 | 1.262 |
| Gold pooled | turnovers | 0.733 | 0.731 | 0.731 | 0.737 |
| Silver 2025–26 | oreb | 0.715 | 0.733 | 0.734 | 0.734 |
| Silver 2025–26 | dreb | 1.461 | 1.519 | 1.515 | 1.515 |
| Silver 2025–26 | rebounds | 1.858 | 1.923 | 1.923 | 1.923 |
| Silver 2025–26 | assists | 1.243 | 1.272 | 1.279 | 1.300 |
| Silver 2025–26 | turnovers | 0.774 | 0.771 | 0.770 | 0.777 |

Note the baseline here is #557's *recent per-minute* arm; #557 retained
`neutral_309` over it (Gold rebounds −0.019 MAE, assists −0.018), so losses
against the retained #557 baseline are larger than shown. Dev folds
2021–22/2022–23 show the same ordering on every statistic.

## Paired decomposition (proxy sample, Monday-week 95%, 10,000 draws, seed 535)

- **Level step — budget-scaled − neutral:** rebounds +0.049 [+0.045, +0.052]
  Gold / +0.066 Silver; assists +0.034 / +0.030; oreb +0.014 / +0.018;
  dreb +0.042 / +0.057 — all wholly above zero. Turnovers −0.0013 Gold /
  −0.0035 Silver (the calibrated TOV level helps slightly). **The shipped
  budget levels, not the shares, drive the rebounds/assists rejection.**
- **Share step — opportunity − budget-scaled:** rebounds −0.001
  [−0.003, +0.001] Gold (zero), dreb −0.0028 / −0.0040 (tiny gains), oreb
  +0.0010, assists +0.0069 [+0.0046, +0.0091] (worse MAE), turnovers
  −0.0006 / −0.0011 (tiny gains). Poisson deltas are positive for every
  statistic (Gold: rebounds +0.032, assists +0.048, turnovers +0.048, oreb
  +0.070, dreb +0.038, all intervals above zero) — per-opportunity shares
  spread predictions in a way the log score rewards even where MAE is
  flat/worse. Reported as a diagnostic divergence, not adoption evidence:
  the primary gate in #557/#558 is paired MAE.
- **Total — opportunity − neutral:** rebounds and assists lose as above;
  turnovers win by −0.0018 Gold [−0.0028, −0.0009] and −0.0046 Silver
  [−0.0056, −0.0036] MAE with Poisson +0.048/+0.046, but ≤0.6% relative —
  below the 1% practical floor. **Per-statistic verdicts: retain direct
  recent rates for rebounds and assists; turnovers recorded as a possible
  minor component (opportunity shares at a calibrated level), not adopted.**
- **Role step — role − opportunity:** assists +0.021 [+0.006, +0.040] Gold
  (+0.021 Silver), turnovers +0.006 [+0.0001, +0.013] Gold (Silver interval
  spans zero); Poisson collapses (assists −0.70 Gold / −0.85 Silver,
  turnovers −0.32 / −0.42) from floored zeros for scenario-absent creators
  who play. Rebounds identical by construction (delta exactly 0).
  **Rejected**: the proxy scenario is not availability evidence, as in #558.

Conditional-on-playing (diagnostic, selection caveat inherited) follows the
same ordering: Gold pooled rebounds neutral 1.954 / opportunity 1.959,
assists 1.373 / 1.407, turnovers 0.901 / 0.900; Silver rebounds 1.939 /
1.947, assists 1.369 / 1.401, turnovers 0.916 / 0.916.

## Slices (proxy MAE, Gold pooled; neutral / opportunity / role)

- **Minutes bands:** regulars (≥25): rebounds 2.431/2.530, assists
  1.904/1.934, turnovers 1.186/1.180. Rotation (10–<25): 2.233/2.280,
  1.429/1.480, 0.866/0.863. Bench (<10): 1.014/1.029, 0.537/0.574,
  0.317/0.318. The opportunity arm loses in every band for rebounds and
  assists; its only band wins are turnovers for regulars/rotation
  (−0.006/−0.003, negligible). Role-change assists hurt regulars most
  (2.000) and slightly help bench (0.562 vs 0.574) because scenario zeros
  are usually right for low-minute players — the same pattern as #558.
- **Absent-creator slates:** role assists 1.337 vs opportunity 1.232 vs
  neutral 1.189 (Gold) — zeroing the scenario creator is harmful even in
  the slice built for it; turnovers role 0.744 vs 0.714.
- **Trade first game:** n=14 Gold / 10 Silver rows; MAEs ≈0.18 rebounds /
  0.05 assists (these pool rows mostly did not play). Reported with counts,
  no conclusion drawn — first games for a new team are outside the #557
  pool by construction.
- **Scenario-absent players:** the opportunity arm (which keeps them) is
  close to neutral here; the role arm's zeros are the Poisson problem
  above, concentrated in this slice.

## Tail behaviour (proxy, Gold pooled)

All arms are under-dispersed against the Poisson(mean) law (the labelled
#557 diagnostic, variance = mean): actual zero fractions exceed predicted
P(0) (rebounds 0.403 vs 0.287 neutral / 0.263 opportunity; assists 0.491 vs
0.424 / 0.372; turnovers 0.582 vs 0.556 / 0.551), and empirical upper tails
are heavier than predicted (rebounds ≥15: actual 0.92% vs neutral 0.61%,
opportunity 0.70%; assists ≥8: 3.87% vs 3.19% / 3.21%; turnovers ≥5: 2.17%
vs 2.03% / 1.86%). The opportunity arm's higher level (+8–10% predicted
means: rebounds 3.03 vs 2.78 actual) moves its upper-tail fractions
slightly closer but its zero fractions further away. Empirical q95
(rebounds 10, assists 7, turnovers 4) sits far above the mean per-row
Poisson q95 (≈5–6 / 4 / 2.3) for every arm — a statement about
between-player heterogeneity and overdispersion, not a calibration claim
for any arm. Silver is the same pattern.

## Limitations

- **Budget levels.** FG-make and rebound budgets inherit the #558 adapter's
  ~10% high level; the decomposition shows this level, not the shares,
  drives the MAE rejection for rebounds/assists. A dev-calibrated budget
  (calibrated on dev folds, frozen pregame) is the named follow-up from
  #558 and would be required before re-testing allocation levels; no
  oracle/realised-level scaling is claimed here.
- **Assisted-share estimation.** The allocable assist level is the trailing
  team assisted share shrunk toward the league share; player-level
  variation enters only through assists-per-teammate-make rates. Raw assist
  predictions exceed the allocable budget in almost every slate, so the
  assist arm operates mostly as budget-renormalised shares; the
  teammate-make cap binds only in extreme make concentration (tested).
- **Rebound opportunity proxy.** Missed FT (all attempts) overcounts
  reboundable misses versus the #556 core's final-FT definition; the dreb
  team category (mean 6.6) absorbs this overcount plus genuine defensive
  team rebounds, which the pinned team logs do not column-separate
  (Limitations in the API map). Player makes from #558 need not sum to the
  core FG-make budget; teammate makes are clipped at zero per player
  (flagged when a player's makes exceed the team total).
- **Proxy eligibility inherited.** Scenario definitions (projected
  participants, absent creator) are the labelled #557/#558 historical-proxy
  scenario, not availability evidence: the role variant's failure tests
  that frozen proxy rule, not true creator-absence redistribution, which
  remains untestable without a dated availability source.
- **Turnover budget provenance.** The TOV total uses trailing team-log
  rates (box proxy x pace), not #555 pilot forecasts, which are unavailable
  at #557 slates; team violations are nevertheless modelled explicitly
  (mean category 0.95 vs realised ≈0.8).
- Poisson scores assume variance = mean (no overdispersion); tail results
  show actuals are over-dispersed relative to every arm's mean law.

## Export

`rebound-assist.csv.gz` (189,566 rows, 103 columns; pregame fields only —
no actuals) carries keys, eligibility basis, proxy play probability, both
minute bases, pace, all opportunity budgets, assisted share/allocable,
per-basis projected makes, slice labels, fallback flags, team categories
per arm, and conditional + unconditional means for all four arms × five
statistics. Consumers must filter on `eligibility_basis` and must not pool
the two minute-basis surfaces; the scorer enforces this.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src PATH="$ROOT/.venv/bin:$PATH" OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
OUT=$(mktemp -d)
python -m pytest tests/test_m12_rebound_assist.py -q
python -m bil.models.m12_rebound_assist --data-root "$ROOT/data" \
  --output "$OUT/evidence.json" --forecasts-csv "$OUT/rebound-assist.csv.gz"
ruff check . && ruff format --check .
mypy src
```

Reference run (2 threads, outputs outside the repo at
`/tmp/m12-559-run/`): evidence runtime 71.1 s in the JSON; CLI refuse-overwrite
verified against the existing evidence path; `BOX_PINS` digests verified by
the #557 loader and recorded in the evidence. Focused tests: 16 passed in
`tests/test_m12_rebound_assist.py`.
