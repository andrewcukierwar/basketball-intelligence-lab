# Team scores from pace and event rates, with a direct control (#556, M12.4.5)

Parent #48. Implementation: `src/bil/models/m12_team.py`
(`m12-team-issue-556-v1`), driver `scripts/m12_team_evidence.py`
(count core `src/bil/models/m12_team_counts.py` untouched), tests
`tests/test_m12_team.py`. Evidence class: **retrospective exploratory
development evidence** on pinned private artifacts under
[m12-contract.md](m12-contract.md). The primary comparison was predeclared
in `docs/agent-runs/2026-12-12-issue-556-counts.md` before any combined
scoring and is preserved unchanged here. No adoption or replacement claim
is made from these inspected development seasons.

**Verdict (falsification rule applied).** The detailed component estimate
**loses to the direct control on margin in every set**: direct-minus-primary
margin MAE is −0.39 (2021–22), −0.51 (2022–23), −0.65 (2023–24), −0.90
(2024–25), −0.78 (Gold pooled) and −1.34 points (Silver), with Monday-week
95% intervals entirely below zero in each case. On totals the direct model
is mixed (better point estimates in the dev folds and 2023–24 with
intervals spanning zero, worse by +0.61 MAE with interval above zero in
Silver, and a large negative level bias from expanding-history drift).
Per the issue's falsification rule the **direct control is kept** where the
detailed estimate loses, the useful component forecasts are retained
separately (the primary team-line export below is a transparent component
forecast for downstream use, not a claimed replacement), and no claim is
made that either should replace anything prospectively. The unfitted
rolling-strength control in fact has the best total MAE in every set.

## Predeclared design (fixed before scoring)

- **Primary:** #553 `rolling_team` pace + #554 `prior_season_box_team`
  shooting + #555 `.control` (trailing team-only) event rates.
- **Named benchmark (explicit):** the `shooting_prior_league` arm (#554
  prior-season *league* shooting, same pace/events). #554's review
  recommends prior-season league as the simple benchmark and prior-season
  team as secondary with no reliable team advantage; the predeclared team
  primary is preserved and this benchmark is compared with it directly
  below — no team advantage is assumed.
- **Single-change ablations:** `pace_candidate` (#553 candidate pace),
  `pace_fixed` (fixed pace, see below), `shooting_combined` (#554 chart
  combined), `events_candidate` (all #555 candidate channels), each single
  event channel (`evt_tov`, `evt_ft_rate`, `evt_trips`, `evt_and_one`,
  `evt_ftconv`, `evt_orb`), and `all_alternatives` (candidate pace +
  combined shooting + candidate events together).
- **Controls:** `direct_ridge` (below) and `rolling_strength` (unfitted
  last-10 home-offence/away-allowed averaging from the same summaries).
- **Fixed pace:** for the 2021–22/2022–23 dev folds the fixed comparator is
  a strictly pre-dev fit from 2019–20/2020–21 shared targets by the same
  #553 math (**99.249** per 48), never the in-sample #39 refit; Gold/Silver
  use the #553 per-48 refit (**98.218**) frozen before those seasons.
- **Direct model:** expanding ridge (λ=10, intercept unpenalised) on
  past-only last-10 regulation points-for/against summaries. Games are
  processed in whole-date batches (`itertools.groupby` on game date): a
  date is forecast from histories and ridge sufficient statistics built
  only on strictly earlier dates, then enters training. Features are the
  teams' mean levels versus the expanding league mean and their
  home-minus-away halves (scaled by 10 points); targets are regulation
  total and home margin. Mutation tests prove later/same-day records
  cannot change an earlier forecast.

Rates enter the lead count core as: `three_share`, made-two/three per FGA
from the #554 arm; turnovers per possession, box FTA per FGA, FT conversion,
shooting-foul (separate ordinary) trips per FGA, and-ones per FGA and
`orb_given_reboundable_miss` as continuation from #555. The core reconciles
possessions = turnovers + FGA + separate trips − offensive continuations,
and points = 2·made twos + 3·made threes + made free throws; incoherent
rates (e.g. trips exceeding FTA/FGA, makes exceeding share bounds) raise
and are counted per arm/game rather than dropped. On this run **no arm/game
was incoherent and no component was missing** for any oriented game.

## Keys, coverage and validation

- Universe: the #553 full scheduled regular-season universe is 6,150 games
  in 2021–22…2025–26. **6,140 are oriented** (5 games each in 2024–25 and
  2025–26 lack a home designation in the box home map and are excluded from
  the oriented universe, counted in `coverage_proof`); predictions are
  built for all 6,140 oriented games **including games whose pace targets
  are quarantined in #552** — points are scored against verified box totals
  (`2·2PM + 3·3PM + FTM`), never requiring admitted pace.
- #554 CSV: SHA-256 verified against the pin supplied from the upstream
  #554 run (`--shooting-predictions-sha256`, observed
  `cbe167a7…89ba34`, recorded in the evidence) before any use. Duplicate
  `(game_id, team_id)` keys fail closed (no last-wins), as do duplicate
  #553/#555/box keys. Every joined #554 row is validated on game date,
  season, Eastern-midnight cutoff (`eastern_origin`), team and opponent;
  every joined #555 forecast on date, season, team and opponent; any
  mismatch aborts before any output is written. No #554 fallback flag
  (`prior_season_box_team_unavailable` etc.) occurs on the eval rows.
- Coverage proof (in the evidence JSON): every arm predicted all 6,140
  oriented games; all 6,140 are scored (box actuals complete); matched
  primary-vs-direct counts equal the scored counts per set
  (1,230 / 1,230 / 1,230 / 1,225 / 2,455 pooled / 1,225). Outputs are
  written only after all validation, each via a sibling temp file replaced
  atomically — never a partial target file.
- **Pregame-only export for #558/#559:** `teamline-primary.csv` (12,280
  rows = 2 per oriented game, outside the repo) carries game/team/opponent
  IDs, season, date, Eastern-midnight cutoff, `is_home`, the primary pace,
  every rate/factor fed to the count core, all expected counts
  (possessions…points), and game total/margin. It contains no realized
  points, minutes, OT or actual rates. Identities verified: per game the
  two expected points sum to `game_total_points` and differ (home−away)
  to `game_margin_home_minus_away` (0 violations in 6,140 games).
- OT: actual final points are scaled by `48/(48+5·OT)` for the primary
  regulation scoring — a disclosed proxy, since overtime scoring rates are
  not regulation rates — and the **no-OT subset is reported separately**
  for primary/fixed/direct in every set (OT games: 58/79/59/60/119 pooled/
  54). The direct margin advantage is present on the no-OT subset too
  (e.g. Gold pooled margin MAE 11.65 direct vs 12.52 primary), so it is
  not an OT-proxy artifact, though OT scaling does lower overall levels.

## Results (regulation-normalised actuals; Monday-week paired intervals)

Uncertainty is #535's: 10,000 paired Monday–Sunday Eastern-week resamples,
seed 535, whole-game sensitivity in the JSON. Team-points MAE pools both
teams (2 errors per game).

| Set (n) | Primary total / margin MAE | Direct total / margin | Rolling total / margin | Prior-league total / margin |
| --- | --- | --- | --- | --- |
| 2021–22 (1,230) | 15.33 / 11.89 | 14.99 / 11.50 | 14.31 / 11.55 | 15.22 / 12.26 |
| 2022–23 (1,230) | 14.89 / 10.98 | 14.61 / 10.48 | 14.19 / 10.72 | 14.68 / 11.08 |
| 2023–24 (1,230) | 14.78 / 12.06 | 14.62 / 11.40 | 14.18 / 11.49 | 14.76 / 12.61 |
| 2024–25 (1,225) | 14.89 / 12.21 | 15.27 / 11.31 | 14.39 / 11.40 | 14.73 / 12.75 |
| Gold pooled (2,455) | 14.83 / 12.13 | 14.94 / 11.36 | 14.28 / 11.45 | 14.74 / 12.68 |
| Silver 2025–26 (1,225) | 15.01 / 13.04 | 15.62 / 11.70 | 14.70 / 11.85 | 14.75 / 13.14 |

Paired contrasts (week intervals; negative favours the first arm):

- **direct − primary, margin:** −0.39 [−0.68,−0.10], −0.51 [−0.76,−0.24],
  −0.65 [−0.96,−0.36], −0.90 [−1.18,−0.61], Gold −0.78 [−0.99,−0.57],
  Silver −1.34 [−1.76,−0.94] — below zero everywhere. **Totals:** point
  deltas −0.34/−0.27/−0.16/+0.38/+0.11 pooled/+0.61 Silver, intervals
  spanning zero except Silver (above zero) — no reliable direct total win.
- **primary − pace_fixed, total:** −1.00/−0.22/−1.03/−0.79/Gold −0.91/
  Silver −0.87 MAE, intervals below zero — rolling pace is worth roughly a
  point of total MAE over fixed pace. **Margin:** deltas −0.006…+0.004,
  intervals tightly around zero.
- **primary − prior-league benchmark, margin:** −0.37 [−0.62,−0.12],
  −0.10 [−0.28,+0.07], −0.55 [−0.74,−0.37], −0.54 [−0.77,−0.31], Gold
  −0.55 [−0.70,−0.40], −0.09 [−0.27,+0.09] Silver. **Totals:** +0.11/+0.21/
  +0.02/+0.16/+0.09 pooled/+0.26 Silver — primary never improves totals
  over the league benchmark and is significantly worse in 2022–23 and
  Silver. Reading: prior-season *team* shooting differentiation helps
  margins in some folds, but there is **no reliable team advantage
  overall** — consistent with #554's recommendation. The league arm is
  retained as the simple benchmark in all tables.

Bias caution: the chart `shooting_combined` arm under-predicts totals by
8.5–12.7 points (team bias −4.2…−6.3). This bias **must not be attributed
to shot mix alone**. #554 measured for that arm both an expanding-window
mix lag (3PA-share bias ≈ −12pp) and conditional conversion drift
(rim ≈ −4.6…−5.0pp, midrange ≈ −2.5…−2.9pp pred−actual); switching the
whole shooting arm in #556 cannot allocate the points bias between mix
and conversion, and no such allocation is claimed here. The same caution
applies in miniature to the primary's fold-varying total bias
(+2.4/−4.4/−0.2/+1.7/−0.8 points): prior-season shooting is a lagged
*level* (mix and conversion together), so its bias tracks era drift in
both, not either alone.

## Ablations and where errors compound

- **Pace candidate vs rolling:** total MAE differences ≤0.2 points (candidate
  slightly worse in most sets), margin differences ≈0.000–0.001 — the same
  falsification outcome as #553 at team-score level: retain rolling.
- **All alternatives together** (`all_alternatives`): margin MAE between
  primary and combined; total MAE tracks the combined arm's large negative
  bias — the shooting-level error dominates the combined arm, not any
  pace/event gain.
- **Events candidate (point deltas vs primary):** margin −0.26/−0.14/−0.23/
  −0.08/−0.19 (Silver) MAE and team-points slightly better in every set;
  total mixed in 2021–22 (+0.10) and better elsewhere by ≤0.14. Single-channel
  point deltas (Gold pooled margin/total): TOV −0.07/−0.02, ORB −0.02/−0.03,
  FT conversion −0.01/−0.01, and-one ≈0.000 (candidate/control rates are
  nearly identical), while FT-rate (+0.01/+0.05) and shooting-foul trips
  (+0.07/+0.02) are slightly *worse* as candidate swaps — the defence
  component helps mainly through turnovers/rebounds and is offset elsewhere.
  These per-channel deltas are point estimates from the arm metrics
  (no separate paired intervals are published for single channels).
- **Compounding mechanism.** (1) Pace is shared and multiplicative: a pace
  error moves both teams' points by ≈1.1 points per possession and the
  total by ≈2.2, but moves the margin only through the (small) difference
  in the teams' points-per-possession — hence pace ablations move totals
  by ~1 point and margins by ~0.00. (2) Every detailed arm has the same
  margin bias within a set (−1.7…−2.5 points; worst in 2022–23) because
  none of the components contains a home-advantage term — pace is shared,
  shooting/events are team-only rates — while the direct model's intercept
  learns the home term from earlier games (margin bias ≈0…+1.1). This
  missing term, not pace or event noise, is the largest single reason the
  detailed margin loses. (3) Shooting *level* lag drives total bias by
  fold and is common to team/league prior-season arms; team differentiation
  on top of it is what improves margins in some folds. (4) Trips and
  continuations enter the FGA denominator, so small FT/ORB rate errors are
  amplified by pace (≈100) through the solved attempt budget — yet the
  resulting total MAE (≈14.8–15.0) is no better than rolling last-10
  points or the #553 downstream control (≈14.5–15.3). Errors compound
  multiplicatively but the components are all lagged expanding/prior
  levels, so decomposition adds variance without a level advantage.

Slices (primary vs direct, Gold pooled): by predicted pace, primary total
bias is +4.5 (≤96, n=227), +1.7 (96–100, n=1,793), −5.2 (>100, n=435) —
extreme predicted-pace bins carry opposite-signed level bias, consistent
with rolling-pace regression to the mean; direct total bias is uniformly
negative (−4.3…−7.6) from expanding-history level drift, while its margin
bias stays near zero in every bin. By predicted three-share, primary total
bias rises from −3.5 (<0.36) to +3.0 (≥0.43); these bins are pregame
predictions (fixed thresholds), sparse at the extremes (Silver has no
<0.36 games), and the full per-set tables are in the evidence JSON. No
slice rescues the detailed margin: direct margin MAE is lower in every
non-empty bin shown.

## Limitations

- Retrospective development evidence only (date-proxy clocks inherited from
  #553–555); inspected seasons cannot support a replacement claim.
- OT actuals are scaled by 48/duration — a disclosed proxy; no-OT subsets
  are reported alongside and show the same ordering.
- 10 scheduled games lack home orientation and are excluded from the
  oriented universe (6,140 of 6,150 accounted for explicitly).
- FT conversion applies one rate to all attempts (including retained
  dead-ball attempts implied by `ft_rate` − trips), and end-of-period /
  special foul sequences are expectation approximations in the count core.
- Per-channel event ablations are point deltas without paired intervals;
  pace/three-share slices use fixed predicted-value bins with sparse
  extremes.
- The direct ridge is an expanding-history model: its total level drifts
  (Silver bias −6.4) even though its margin (with the learned home term)
  wins. Neither arm is proposed for adoption on this evidence.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2
OUT="${TMPDIR:-/tmp}/m12team556"; mkdir -p "$OUT"   # this run: $TMPDIR/m12team556
"$ROOT/.venv/bin/python" -m pytest tests/test_m12_team.py tests/test_m12_team_counts.py -q
"$ROOT/.venv/bin/python" -m bil.models.m12_shooting --data-root "$ROOT/data" \
  --output "$OUT/shooting-evidence.json" \
  --predictions-output "$OUT/shooting-predictions.csv"
SHOOTING_SHA256=$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$OUT/shooting-predictions.csv")
"$ROOT/.venv/bin/python" scripts/m12_team_evidence.py --data-root "$ROOT/data" \
  --output "$OUT/team-evidence.json" \
  --shooting-predictions "$OUT/shooting-predictions.csv" \
  --shooting-predictions-sha256 "$SHOOTING_SHA256" \
  --teamline-output "$OUT/teamline-primary.csv"
"$ROOT/.venv/bin/ruff" check . && "$ROOT/.venv/bin/ruff" format --check .
PYTHONPATH=src "$ROOT/.venv/bin/mypy" src
```

Verified run (this worktree, 2 threads): #554 CSV SHA-256
`cbe167a79ae574d4e09eb4fe748a50d873d9ff64e6fe53016c7bac2daf89ba34`;
driver runtime 275.8 s (JSON `runtime_seconds`); evidence and team-line
export written only under `$OUT` outside the repository. Focused plus
upstream tests: 90 passed; Ruff check clean; format check 1,026 files;
mypy clean on 266 source files.
