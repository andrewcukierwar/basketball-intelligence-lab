# Count-based primary-creator absence rule for assists/turnovers (#609)

Follow-up from the #559 B2/NB5 review. Implementation:
`src/bil/models/m12_creator_rule.py` (`m12-creator-rule-issue-609-v1`),
tests `tests/test_m12_creator_rule.py`. Evidence class: **retrospective
proxy development evidence** under [m12-contract.md](m12-contract.md). It
reuses the #559 slates, budgets, minutes and arms verbatim (imported, not
modified) and changes only the creator definition.

**Verdict (predeclared falsification applied).** The count-based definition
fixes the fringe-selection defect mechanically — on the unconditional
surface, scenario-absent flagged slates fall from 2,504 (old per-minute
rule) to 183, and the flagged creators' median #39 expected minutes rise
from 2.6 to 32.6 (starter level) — but the creator-only redistribution
variant is **rejected**: on the primary creator-absent slice it loses to
`opportunity_alloc` on Gold pooled assists MAE +0.366 [+0.319, +0.419] and
turnovers +0.147 [+0.126, +0.163] (Poisson −5.09 / −2.45), and on Silver
assists +0.305 / turnovers +0.125 with intervals spanning zero (n=523).
It therefore fails the frozen both-sets gate on every arm of the rule.
`opportunity_alloc` is retained as the base and **no creator redistribution
is adopted** (this does not disturb #559's own verdict that direct recent
rates were retained over the opportunity level step for rebounds/assists).
The rejection scope is this count-based definition on the #559
recent-team proxy scenario — not true primary-creator absence, which
remains untestable without a dated availability source. The remaining
flagged creators are high-projected-minutes players (median expected
32.6 min) whose recent-team appearance fraction is below 0.5 — the proxy
mostly flags returns/trades/re-entries that #39 minutes already project
to play — so zeroing them is heavily Poisson-penalized, replicating the
#558/#559 vacancy failure in concentrated form (one floored creator per
absent slate instead of every scenario-absent player).

## STEP-0 map (current rules, verified in code)

- **#559 per-minute creator** (`m12_rebound_assist.allocate_slate`):
  among positive-basis-minute players, creator = max recent (ast+tov)
  per minute with tie to smallest player_id; the rate is window
  (ast+tov)/window-minutes over the last ten positive-minute
  strictly-earlier appearances with both counts known (expanding league
  fallback). Absent = eligible set (basis minutes > 0 and proxy
  `p_play >= 0.5`) nonempty and creator not in it. The #559 role arm
  then zeroed **every** scenario-absent player's ast/tov (B2 flaw:
  11,851 positive-assist rows zeroed unconditional in #559, only 2,438
  creators) and redistributed the player totals over eligible players.
- **#558 vacancy creator** (`m12_shot_allocation.allocate_slate`): same
  `p >= 0.5` projected-participant proxy, creator = highest recent
  attempt rate per minute over all pool players. Consistent with #559's
  scenario definition; #609 keeps the scenario definition and changes
  only the creator definition, as frozen by the lead.

## Frozen design (predeclared in code before scoring)

- **Count-based creator.** `creation_load = handler_rate_per_min ×
  projected_minutes`, with `handler_rate_per_min` the #559 recent-window
  rate above (strictly-earlier inputs only) and projected minutes the
  slate basis minutes (#557 expected unconditional / #309 conditional).
  Creator = argmax load among positive-basis-minute players, tie to
  smallest player_id. `recent_ast_tov_per_game` (window ast+tov / known
  window games) is reported alongside; with a window present the load
  equals per-game × projected minutes / mean recent minutes per game,
  i.e. projected assist+TOV volume for this game.
- **Absent (proxy scenario, labelled).** Identical to #559/#558:
  eligible = basis minutes > 0 and `p_play_proxy >= 0.5` (known); the
  creator is scenario-absent when the eligible set is nonempty and does
  not contain the creator.
- **Variant `count_creator_alloc`.** Only when the count creator is
  scenario-absent: the creator's opportunity ast/tov are set to exactly
  zero and that share alone is redistributed proportionally to the
  remaining eligible handlers' #559 ast/tov weights (assists
  water-filled under teammate-make caps; cap shortfall to the assist
  residual, flagged — 0 shortfall slates occurred). Every other player,
  including non-creator scenario-absent players, keeps the opportunity
  arm unchanged; oreb/dreb are copied unchanged. Creator-present slates
  are an exact no-op (asserted in code, observed delta exactly 0).
  Conservation is enforced fail-closed: turnover player sum preserved
  exactly; assist player sum + shortfall = opportunity assist sum.
- **Real-data weights.** Opportunity counts are proportional to #559 raw
  weights under the uniform per-slate reconcile scaling, so the run
  redistributes with opportunity counts as proportional weights (the
  synthetic #559-slate adapter in code recomputes the raw formulas
  directly; both paths tested). The replicated old per-minute creator
  matches #559's flagged slates exactly (0 mismatches in 24,600
  slate-bases; conditional old-absent slates 2,549, reproducing #559).
- **Falsification (frozen).** Adopt only if on the creator-absent slice
  assists beat `opportunity_alloc` (paired Monday-week MAE delta < 0,
  95% interval wholly below 0, 10,000 draws, seed 535) on **both** gold
  pooled and silver 2025-26, and turnovers beat it or are not
  significantly worse (interval not wholly above 0).

## Creator population: count rule vs #559 fringe rule

Unconditional surface (headline), 12,300 slates per basis:

| Rule | Flagged-absent slates | Selected: median expected min | Absent subset: median expected min | Absent: median p_play | Absent: median load |
| --- | ---: | ---: | ---: | ---: | ---: |
| Old per-minute (#559) | 2,504 | 26.0 | 2.6 | 0.250 | 0.85 |
| Count-based (#609) | 183 | 32.0 | 32.6 | 0.333 | 9.11 |

All-selected count creators: median p_play 0.917, median recent
(ast+tov)/game 9.3, median load 8.68. On the conditional surface the old
rule reproduces #559 exactly (2,549 flagged; median p_play 0.25, median
expected minutes 2.3, median conditional minutes 14.4) while the count
rule flags 690 slate-bases with absent-subset median expected minutes
10.3 and conditional minutes 25.1. Plainly: the count rule no longer
selects fringe low-minute players; the players it flags absent are
starter-minute players by projection whose *recent-team* appearance
fraction is low. That distinction is the mechanism of the rejection
below, not a defect in the population definition.

## Results (historical-proxy MAE, unconditional surface)

All rows:

| Set | Stat | Opportunity | Old role (#559) | Count creator (#609) |
| --- | --- | ---: | ---: | ---: |
| Gold pooled | assists | 1.241 | 1.262 | 1.249 |
| Gold pooled | turnovers | 0.731 | 0.737 | 0.734 |
| Gold pooled | rebounds | 1.852 | 1.852 | 1.852 |
| Silver 2025-26 | assists | 1.279 | 1.300 | 1.284 |
| Silver 2025-26 | turnovers | 0.770 | 0.777 | 0.772 |
| Silver 2025-26 | rebounds | 1.923 | 1.923 | 1.923 |

Creator-absent slice (primary; paired Monday-week 95%, seed 535):

| Set | Contrast | Assists ΔMAE [CI] (n) | Turnovers ΔMAE [CI] |
| --- | --- | --- | --- |
| Gold pooled | count − opportunity | +0.366 [+0.319, +0.419] (1,526) | +0.147 [+0.126, +0.163] |
| Gold pooled | count − old role | −0.315 [−0.457, −0.190] | −0.125 [−0.201, −0.058] |
| Silver | count − opportunity | +0.305 [−0.292, +0.330] (523) | +0.125 [−0.047, +0.159] |
| Silver | count − old role | −0.588 [−0.661, +0.169] | −0.311 [−0.340, +0.045] |

Poisson deltas on the Gold absent slice: count − opportunity assists
−5.09, turnovers −2.45 (floored creator zeros); count − old role
assists +3.58 — the new arm is much less bad than the old role arm on
these slates because it zeroes one player instead of every
scenario-absent player, but both lose to keeping the opportunity shares.
Creator-present slice: delta exactly 0.0 on assists/turnovers/rebounds
(point and interval), by construction and asserted. Dev folds
(2021-22/2022-23) show the same absent-slice direction (+0.38/+0.30
assists). All-rows count − opportunity: Gold assists +0.007
[+0.001, +0.015], turnovers +0.003 [+0.000, +0.006]; Silver intervals
span zero. Conditional surface (diagnostic): Gold assists
opportunity 1.407 / old 1.439 / count 1.414, turnovers 0.900 / 0.908 /
0.902 — same ordering.

Creator-minutes-band slices (point MAE, Gold): in
`creator_regular_ge25` slates (n=70,790 rows; the absent creators sit
here) assists opportunity 1.229 / old 1.251 / count 1.237; in
`creator_rotation_10_to_25` (n=5,714) 1.389 / 1.409 / 1.393. No
`creator_bench_lt10` bucket arises on the headline sets — the count
creator is never a bench-minutes player there.

## Traded slice and frontcourt disposition

- **Traded/first-game rows: n=24 per surface in total** (14 in
  2023-24 gold, 10 in 2025-26 silver, 0 in dev seasons) — recomputed
  here and identical to #559. Structurally tiny because the #557 pool
  requires a recent appearance for the team; all three arms score
  identically on those rows (Gold assists MAE 0.047, Silver 0.107).
  Underpowered: no conclusion is drawn, seasons are not pooled
  silently, and a pooled-seasons/multi-season traded design is recorded
  as required follow-up before any traded-player claim.
- **Frontcourt role for rebounds: untestable in this pool, rebounds
  unchanged by design.** #559 slate inputs/rows carry no position or
  frontcourt identifier and export no per-opportunity oreb rate, so
  "top oreb-rate big absent → redistribute dreb" cannot be defined from
  the pinned pool without a new estimator. The variant copies oreb/dreb
  from `opportunity_alloc` exactly (rebounds MAE identical above) and a
  dated frontcourt/position source is required follow-up work.

## Invariants and coverage

12,300 slates allocated per basis from the imported #559 build; 0
old-creator replication mismatches; 10 handler-fallback players per
basis; 0 assist-cap shortfall slates; no impossible counts (conservation
and cap identities enforced fail-closed in the pure core, tested
synthetically). Creator-present no-op, non-creator-absent untouched,
creator-share-exactly-once redistribution, and future-mutation invariance
are unit-tested.

## Limitations

- **Proxy absence is not tonight's absence.** The scenario flag is the
  #557 recent-team appearance fraction; flagged count creators are
  projected for starter minutes yet flagged, and zeroing them fails
  decisively. True primary-creator absence needs dated availability
  evidence (injury/rotation news), which the pinned pool lacks — the
  same inherited caveat as #557/#558/#559, now demonstrated for the
  count-based definition too.
- **Small absent slice.** 183 unconditional absent slates over five
  seasons (Gold pooled 1,526 rows, Silver 523); Silver intervals span
  zero. The gate requiring both headline sets is what rejects, and the
  Gold interval is wholly adverse.
- **Weights.** Real-data redistribution uses opportunity counts as
  weights proportional to #559 raw weights (uniform scaling cancels);
  shown in code and cross-checked by the exact old-rule replication.
- Poisson scores assume variance = mean, as in #557/#559; the floored-zero
  collapse is the diagnostic of record for the creator row.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src PATH="$ROOT/.venv/bin:$PATH" OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
OUT=$(mktemp -d)
python -m pytest tests/test_m12_creator_rule.py -q
python -m bil.models.m12_creator_rule --data-root "$ROOT/data" \
  --output "$OUT/evidence.json" --forecasts-csv "$OUT/creator-rule.csv.gz"
ruff check . && ruff format --check .
mypy src
```

Reference run (outputs outside the repo at `/tmp/m12-609-run/`): evidence
runtime 85.2 s in the JSON; CLI refuse-overwrite and refuse-inside-repo
verified; clean-copy and installed-layout (site-packages copy) imports
pass from a neutral cwd with no filesystem access. Focused tests: 11
passed in `tests/test_m12_creator_rule.py`; subset
(creator-rule + rebound-assist + shot-allocation) 48 passed; full suite
2,661 passed, 4 skipped.
