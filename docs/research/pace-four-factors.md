# Pace and Four Factors reconciliation (#552, M12.4.1)

Parent #48. Implementation: `src/bil/data/pace_four_factors.py`
(`pace-four-factors-issue-552-v1`), tests `tests/test_pace_four_factors.py`.
Evidence class: retrospective accounting reconciliation on pinned private
artifacts already on disk. No new feeds were collected, no frozen module was
modified, and no stable-RAPM/model-row count is used anywhere below as a
possession denominator.

**Verdict.** One team-game target table can be published now, but only with
the possession source attached to every row — and headline admission is
reserved for rows with true play-by-play on **both** sides. True accepted
play-by-play possessions, the reported box `poss`, and the team-rebound-
corrected box estimate are three close but *different* conventions (pooled
biases vs. true: reported +1.07, corrected estimate +0.19 possessions per
team-game). The uncorrected box estimate needed by the #303 schema runs
+2.69 high and is published only as a flagged approximation. Mixing sources
in one unlabelled pace/turnover column would move targets by 1–3
possessions per game, which is the size of the effects downstream
forecasting wants to measure. Every row without valid true possessions for
its own team or the opponent — box-only, pilot-rejected, or unresolved —
is quarantined from the headline table even when an estimate is available
(2022–23: 2,439 admitted of 2,584 true-joined team-games; pooled over 19
seasons: 46,016 of 48,608).

## Definitions

All rates are per team-game (one row per side, both sides always emitted).
`min` is team minutes in the box (48.0 regulation; 53.0/58.0/… per OT period).

| Target | Numerator | Denominator | Notes |
| --- | --- | --- | --- |
| `efg_pct` | FGM + 0.5·3PM | FGA | 3PM is a subset of FGM. Zero FGA ⇒ missing, quarantined. |
| `ft_rate` | FTA | FGA | The fourth factor is **attempts**. Box FTA includes technical/flagrant attempts (official-box convention). |
| `ftm_per_fga` | FTM | FGA | Published separately; it is *not* the free-throw rate (it belongs with TS%). |
| `ftr_ordinary` | FTA − technical − flagrant FTA | FGA | Only when play-by-play FT-class counts are supplied; `None` from box alone. |
| `tov_rate` | TOV | primary possessions (below) | Team's own trips, not the game average. |
| `orb_share_box` | OREB (credited) | OREB + opponent DREB (credited) | Excludes team rebounds from both terms; flagged `orb_box_credited_only` on every row. |
| `orb_share_incl_team_rebounds` | OREB + offensive team rebounds | + opponent DREB + opponent defensive team rebounds | Separate estimate, only when caller-classified team-rebound counts exist for both sides. |
| `pace48_*` | possessions | minutes, scaled ×48/min | 48-minute normalisation; an OT game's raw count is never used as pace. |

### Possessions: true vs. estimated vs. reported

**True accepted possessions** (pilot `possession.parquet`, `status='accepted'`,
full game, both teams). A possession ends at a made field goal, a made final
free throw of an ordinary trip, a defensive (real) rebound, a turnover, or a
counted period end. In pbpstats' `count_as_possession` rule inherited by the
pilot, a possession in progress at a period end counts only if it lasted
more than 2 seconds (or produced a made shot/free throw in the final
2 seconds); shorter dribble-outs are `excluded`. Pooled over the canonical
cohort, excluded possessions total 54,337 (2022–23: 2,756, of which 2,617 are
period-end), i.e. about 1.1 excluded period-end possessions per team-game.
They are recorded on the row (`excluded_period_end`) and never counted.

**Free-throw trips.** An ordinary shooting-foul trip is 2 attempts (3 on a
three-point foul); an and-one is 1 attempt but the field-goal attempt is the
same possession. A made *final* ordinary free throw ends the trip.
A **missed final free throw** does not by itself end anything: a defensive
rebound ends the possession at the rebound, an offensive rebound continues
the same possession, and a miss at the buzzer with no live rebound ends it
at the period end (`classify_final_ft` encodes all four cases).
**Technical and flagrant free throws are not possession trips** — they are
dead-ball points (the pilot score ledger already routes them as
`unassigned_dead_ball`), they neither start nor end a possession, and the
ball is retained/inbounded by the fouled team. Flagrant-trip free throws
likewise do not transfer possession. Away-from-play/inbound-foul free
throws follow the same retention rule.

**Offensive continuations.** A missed shot (or missed final free throw)
rebounded by the offence is the same possession. In the box estimator this
is the `−OREB` term: one more FGA with one more OREB adds no possession
(fixture-tested).

**Team rebounds.** A rebound credited to no player (ball out of bounds,
dead-ball and placeholder rebounds in play-by-play) is a *team rebound*.
In the pinned Bill Mill logs the box `oreb`/`dreb` columns are exactly the
player sums (verified: 0 mismatches in 20 of 23 pinned seasons; the
exceptions are 2003–04 with 6 OREB / 11 DREB team-games and one DREB
team-game each in 2010–11 and 2017–18), while a separate `team_oreb`
column carries offensive team rebounds. In 2022–23 play-by-play, player-attributed rebound
events reproduce box `reb` exactly in 2,413 of 2,416 regular-season
team-games, and there are ≈8.0 additional no-player rebound events per
team-game (≈5.4 after missed field goals, ≈2.7 after missed free throws).
Consequences, both published rather than hidden:

- box `orb_share_box` understates available rebounds (denominator misses
  team rebounds) — hence the flag and the separate incl-team estimate;
- a box possession estimate that subtracts only credited OREB overcounts
  by the offensive team rebounds (≈2.5 per team-game pooled).

**Estimated possessions.** `FGA + 0.44·FTA − OREB − team_oreb + TOV`
(`box_est44t`) when `team_oreb` exists; `FGA + 0.44·FTA − OREB + TOV`
(`box_est44`) otherwise. The 0.44 coefficient is the reciprocal of the
average attempts per shooting trip (mix of 1/2/3-attempt trips and
and-ones); it is a long-run average, not a per-trip truth.

**Reported possessions.** The historical box `poss` column. It is *not*
the same convention as true accepted: pooled bias +1.07/team-game, and in
2022–23 `poss − true − excluded` is 0 for 2,004 of 2,584 team-games and
within ±1 for 97.4% (corr(poss−true, excluded) = 0.82) — i.e. the reported
count is consistent with counting the period-end possessions the pilot
excludes. Reported and true must therefore never be pooled unlabelled.

**Published denominator precedence** on each row: true accepted (when the
team has full-game PBP and zero unresolved possessions) → `box_est44t` →
reported `poss` → `box_est44` (approximation only). `poss_true`,
`poss_est44t`, `poss_est44` and `poss_reported` are all published alongside
`poss_primary`/`poss_source` so downstream code can re-derive any series.
Precedence for *publication* is not admission: a row is headline-admitted
only when its own true count is valid **and** the opponent's true count is
valid (present, accepted > 0, zero unresolved). Otherwise the estimated
pace/TOV columns remain on the row as separate, flagged estimates and the
row is quarantined — symmetrically for both teams (see Admission rules).

## Historical evidence (canonical pilot cohort, 19 seasons)

Box rows: the `BOX_PINS` team logs (002 regular + 004 playoff prefixes only).
Play-by-play: `season_sources()` pilot builds. Joined on
`(game_id, offense team)`: 24,304 games, 48,608 team-games,
1,388 OT games (56–92 per season), mean true possessions 95.64/team-game.
781 team-games (1.6%) have ≥1 unresolved possession.

Pooled discrepancy vs. true accepted possessions, per team-game:

| Estimator | Bias | MAE | Within 2 | Within 3 | Within 4 |
| --- | --- | --- | ---: | ---: | ---: |
| `box_est44t` (subtracts `team_oreb`) | +0.19 | 0.99 | 89.4% | 98.0% | 99.7% |
| reported box `poss` | +1.07 | 1.07 | 92.8% | 98.9% | 99.8% |
| `box_est44` (no `team_oreb`) | +2.69 | 2.81 | 39.7% | 59.4% | 75.5% |

Both-sides sanity (from the evidence script): true counts differ by ≤2
possessions in 99.6% of games (0: 8,846 games; 1: 12,053; 2: 3,317; 3: 86;
4: 2; mean gap 0.78); estimated (`est44t`) both-sides gaps are ≤5 in 99.8%
of games (mean gap 1.30) and reported-`poss` gaps ≤2 in 99.5% (mean 0.77).
Under the both-sides-true admission rule, 46,016 of 48,608 joined
team-games (94.7%) are headline-admitted pooled.

Per-season coverage, bias, and admitted counts (games here are the joined
002/004 games; OT counted at ≥52.5 box minutes, so fractional-second
regulation minutes such as 48.03 are not OT):

| Season | Games | Team-games | OT games | Admitted | Mean true poss | `est44t` bias | reported bias |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2004–05 | 1,286 | 2,572 | 83 | 2,467 | 91.8 | +0.01 | +1.06 |
| 2005–06 | 1,308 | 2,616 | 92 | 2,523 | 91.3 | +0.07 | +1.08 |
| 2006–07 | 1,287 | 2,574 | 88 | 2,462 | 92.4 | +0.26 | +1.09 |
| 2007–08 | 1,300 | 2,600 | 64 | 2,500 | 92.7 | +0.14 | +1.07 |
| 2008–09 | 1,305 | 2,610 | 77 | 2,489 | 92.2 | +0.17 | +1.07 |
| 2009–10 | 1,302 | 2,604 | 72 | 2,497 | 93.0 | +0.20 | +1.07 |
| 2010–11 | 1,297 | 2,594 | 86 | 2,480 | 92.3 | +0.26 | +1.04 |
| 2012–13 | 1,285 | 2,570 | 83 | 2,465 | 92.5 | +0.05 | +1.02 |
| 2014–15 | 1,296 | 2,592 | 82 | 2,504 | 94.5 | +0.02 | +1.03 |
| 2015–16 | 1,293 | 2,586 | 77 | 2,493 | 96.0 | +0.09 | +1.02 |
| 2016–17 | 1,288 | 2,576 | 69 | 2,420 | 96.4 | +0.32 | +1.06 |
| 2018–19 | 1,286 | 2,572 | 62 | 2,329 | 99.9 | +0.35 | +1.21 |
| 2019–20 | 1,123 | 2,246 | 74 | 2,098 | 100.3 | +0.34 | +1.07 |
| 2020–21 | 1,157 | 2,314 | 59 | 2,193 | 99.0 | +0.24 | +1.07 |
| 2021–22 | 1,306 | 2,612 | 56 | 2,455 | 98.0 | +0.29 | +1.06 |
| 2022–23 | 1,292 | 2,584 | 83 | 2,439 | 99.2 | +0.34 | +1.11 |
| 2023–24 | 1,299 | 2,598 | 60 | 2,447 | 98.3 | +0.28 | +1.05 |
| 2024–25 | 1,289 | 2,578 | 63 | 2,353 | 98.8 | +0.20 | +1.06 |
| 2025–26 | 1,305 | 2,610 | 58 | 2,402 | 99.4 | −0.04 | +1.06 |

Box pins also exist for 2003–04 (1,271 games), 2011–12 (1,074), 2013–14
(1,319) and 2017–18 (1,312) with the same 50-column schema including
`poss`/`team_oreb`, but those seasons are not in the canonical
`season_sources()`/stint-split cohort used here, so no true-possession
reconciliation is claimed for them in this issue.

## #303 live-box schema comparison

`data/processed/2026-27/issue-303-espn-box-crosswalk-v1/team_game_logs.parquet`:
303 admitted games (all `002`), 606 team-games, season column 2027 (ending
year ⇒ start 2026), game dates 2026-10-20…2026-11-30 per the crosswalk
capture manifest. Minutes: 289 games at 48.0, 13 at 53.0, 1 at 58.0
(14 OT games, matching the crosswalk `max_period` breakdown).
`reb = oreb + dreb` and player sums match team `oreb`/`dreb` on all 606
rows; `pfd`/`blka` are NULL on all 606 rows.

Schema: 29 columns vs. 50 in the historical pins. The 303 schema lacks
`poss`, `team_oreb`, `pace`/`pace_per40`/`e_pace`, `efg_pct`, `ts_pct`,
`oreb_pct`/`dreb_pct`/`reb_pct`, `tm_tov_pct`, the rating block, `pie`, and
the ast-ratio block. Every Four-Factors numerator/denominator except
possessions is present (fgm/fga/fg3m/fg3a/ftm/fta/oreb/dreb/tov/min), so
eFG%, FTA/FGA, FTM/FGA and box ORB share are exact box ratios there; pace
and TOV rate can only use the uncorrected estimator. Module CLI on the 303
file: 606 rows, all `box_est44_no_team_oreb`, 0 headline-admitted,
mean `poss_est44` 101.5, mean approx pace48 101.0 — published as the
separate approximation the falsification rule requires, with the pooled
historical expectation that it overstates true possessions by ≈+2.7
(≈+2.5–3.0 in every canonical season; the 303 file itself has no
play-by-play denominator in this table, and stable live RAPM row counts
were deliberately not substituted).

For contrast, the module CLI on 2022–23 (box pin `issue-5-v2` + pilot
`issue-19-v6` possessions) emits 2,782 box rows: 2,628 supported-prefix
team-games of which 2,584 join to pilot PBP (2,554 take the true source;
30 rows with unresolved possessions fall back to the estimator and stay
quarantined), **2,439 admitted headline rows**, mean true possessions 99.2
per joined team-game. The other 44 supported rows have no PBP at all — 22
pilot-rejected games including `0022200515` and `0022201043`, both sides
now quarantined rather than admitted on their estimates — and 26 further
rows lost admission because the *opponent* side had unresolved possessions
(no asymmetric admission). The 154 non-002/004 rows in the pin are flagged
`unsupported_game_prefix` and never admitted. Remaining single-sided
admissions (83 games with one admitted side) are own-side discrepancy
quarantines only: the admitted side still has valid true evidence for
both teams.

## Admission thresholds (quarantine rules)

A row is headline-admitted only if no quarantine flag fires (informational
definition flags `estimated_*`/`reported_*`/`orb_box_credited_only`/
`box_fta_includes_technical_flagrant` do not block):

- missing/non-reciprocal opponent box side, unsupported game prefix;
- **no valid true possessions for the team or for the opponent**
  (`missing_true_pbp` / `missing_opponent_true_pbp` /
  `opponent_unresolved_pbp_possessions`): box-only rows, pilot-rejected
  games with no possession rows, and rows whose estimated/reported
  fallback would otherwise look usable are all quarantined, and valid
  evidence on one side never admits the team while the other side's
  evidence is missing or unresolved;
- any missing/negative/inconsistent count, `reb ≠ oreb+dreb`, unequal
  minutes across sides;
- zero denominator for any headline rate (fixture: FGA = 0 quarantines
  eFG%/FT-rate but keeps ORB share published);
- any unresolved play-by-play possession for the team (true denominator
  then falls back to the estimator and the row stays quarantined);
- |estimate − true| > max(3, 3%·true) for `est44t` or reported `poss`
  when a true count exists (pooled pass rates 98.0%/98.9% show this admits
  the reconciled bulk and quarantines the definitional tail);
- both-sides estimated gap > 5 possessions on published estimate rows
  (99.8% pooled pass rate; true gaps exceed 2 in only 0.4% of games).

## Fixtures

`tests/test_pace_four_factors.py` (23 tests): OT 53-minute pace
normalisation; technical free throw as non-trip (box FTA/FGA includes it,
ordinary-trip rate excludes it, estimator adds 0.44); missed final free
throw with defensive rebound / offensive rebound / period end / made final
free throw (`classify_final_ft`); offensive-rebound continuation cancelling
in the estimator; team rebounds subtracted in `est44t` but excluded from
box ORB share (and included in the separate incl-team share, 13/47 on the
fixture); zero FGA and zero ORB denominators; true-vs-estimate discrepancy
quarantine at the 3-possession tolerance; unresolved-PBP fallback;
excluded period-end possessions never counted; #303-schema rows as
approximation-only; missing opponent; adapter test on a synthetic
303-style parquet (no `poss`/`team_oreb` columns). Review-fix regressions:
box-only/estimated/reported rows without true PBP are published but never
admitted; a pilot-rejected game (`0022200515` fixture) quarantines both
sides; missing or unresolved opponent PBP blocks the otherwise-valid team
symmetrically. The technical-FT and missed-final-FT rules are also covered
by an **integrated synthetic-event fixture**: a 10-event stream is counted
by `pbp_team_game_from_events` (which routes final attempts through
`classify_final_ft`) into `PbpTeamGame` rows, and the published targets are
asserted end-to-end (poss_true 3/3, pace48 3/3, B `ft_rate` 0.5 vs
`ftr_ordinary` 0.0, `tov_rate` 1/3) — not by the helper alone. The real-data
adapter counts parser possessions directly; the synthetic counter is the
fixture/replay adapter implementing the same normative rules.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_pace_four_factors.py -q
"$ROOT/.venv/bin/ruff" format src/bil/data/pace_four_factors.py tests/test_pace_four_factors.py scripts/pace_four_factors_evidence.py
"$ROOT/.venv/bin/ruff" format --check .
"$ROOT/.venv/bin/ruff" check src tests/test_pace_four_factors.py scripts/pace_four_factors_evidence.py
PYTHONPATH=src "$ROOT/.venv/bin/mypy"
# Pooled 19-season evidence (bias/MAE/within-2/3/4, both-sides gaps, per-season):
PYTHONPATH=src "$ROOT/.venv/bin/python" scripts/pace_four_factors_evidence.py \
  --data "$ROOT/data" --output /tmp/pace552/evidence-19-season.json
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.data.pace_four_factors \
  --box "$ROOT/data/raw/2022-23/issue-5-v2/team_game_logs.parquet" \
  --possessions "$ROOT/data/processed/2022-23/issue-19-v6/possession.parquet" \
  --output /tmp/pace552/targets-2022-23.csv --summary /tmp/pace552/summary-2022-23.json
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.data.pace_four_factors \
  --box "$ROOT/data/processed/2026-27/issue-303-espn-box-crosswalk-v1/team_game_logs.parquet" \
  --output /tmp/pace552/targets-303.csv --summary /tmp/pace552/summary-303.json \
  --source live_303
```

The evidence script loads each `season_sources()` season's box pin and pilot
possession table, builds targets through this module, and writes
`bil.data.pace_four_factors.reconciliation_summary` (pooled + per-season
estimator stats and both-sides gaps) as JSON; its pooled output reproduces
the table above exactly (48,608 joined team-games, 46,016 admitted).

## Limitations

- Headline admission now requires true PBP on both sides, so box-only
  seasons and the #303 partial season contribute no headline rows at all;
  their estimated pace/TOV columns are published separately and must not
  be joined onto the headline series.
- The pilot adapter does not classify technical/flagrant FTA or team
  rebounds from the pilot event table (no missed-shot linkage is stored
  there), so `ftr_ordinary` and `orb_share_incl_team_rebounds` are `None`
  in adapter-built tables; the 2022–23 team-rebound numbers above are a
  lag-window diagnostic on pilot events, not a published target column.
- `pace48_true` inherits the parser's ≤2-second period-end exclusion; the
  reported box count does not. The two series differ by ≈+1/team-game by
  construction and must not be spliced.
- 0.44 is a pooled average trips coefficient; per-game trip composition
  (and-ones, technicals) makes individual estimates noisy (MAE ≈1 even for
  the corrected estimator).
- #303 coverage is a partial season (303 of 1,230 regular-season games
  through 2026-11-30); nothing here estimates 2026–27 true possessions.
- Box-only canonical-cohort gaps (2003–04, 2011–12, 2013–14, 2017–18) are
  not reconciled against play-by-play in this issue.
