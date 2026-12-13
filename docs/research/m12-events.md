# M12 possession-event forecasts: turnovers, free throws, rebound continuations (#555, M12.4.4)

Parent #48. Implementation: `src/bil/models/m12_events.py`
(`m12-events-issue-555-v1`), tests `tests/test_m12_events.py`, evidence CLI
`scripts/m12_events_evidence.py`. Evidence class: retrospective development
replay on pinned private artifacts under the
[shared contract](m12-contract.md) and the
[#552 factor definitions](pace-four-factors.md). Every forecast row carries
`time_basis=retrospective_date_proxy` and an origin at Eastern midnight on
`game_date`; nothing here is a witnessed pregame forecast. Forecasts carry no
grade-side metadata (no admission/outcome field on `EventForecast`).

**Verdict, per channel (falsification).** The frozen offence+defence
candidate beats the trailing team-only control only sporadically: its paired
week-bootstrap interval for absolute rate error is wholly below zero for
turnover rate in 2022–23, 2024–25 and Silver 2025–26, and for FTA/FGA in
pooled Gold and Silver, but includes zero in most other fold/channel cells,
and no cell reaches a 1% relative MAE reduction except 2022–23 turnover rate
(−2.3%) and Silver FTA/FGA (−1.1%). FT conversion and box ORB share show no
reliable defence gain anywhere. Per the issue's falsification rule the
defence component is therefore **not adopted as a blanket replacement**: the
API publishes candidate, control, components and modes for every channel so
#556 can select per channel, and the control remains the default where the
interval is inconclusive. These are development estimates on previously
inspected seasons, not a registered adoption claim.

## Keys, clock and channels

Rows are regular-season (`002`) paired team-games on canonical
`(game_id, team_id)` keys. State for a game date uses only admitted rows with
a strictly earlier `game_date` (whole-date batches, so same-day games never
leak into each other; see mutation tests). Training/scoring rows are the
#552 headline-admitted rows (true accepted possessions for both teams).

| Channel | Events / denominator | Kind |
| --- | --- | --- |
| `tov_rate` | box TOV / true possessions | probability |
| `tov_live_share` | steal turnovers / classified turnovers | probability |
| `ft_rate` | box FTA / FGA | **rate per FGA (can exceed 1)** |
| `ftr_ordinary` | ordinary FTA / FGA | rate per FGA |
| `fta_deadball_rate` | technical+flagrant FTA / FGA | rate per FGA |
| `and_one_per_fga` | and-one trips / FGA | rate per FGA |
| `shooting_foul_trips_per_fga` | ordinary trips without a preceding make / FGA | rate per FGA |
| `fouls_drawn_per_possession` | all opponent foul events / team possessions | rate per possession |
| `ft_conversion` | FTM / FTA | probability |
| `orb_share_box` | credited OREB / (OREB + opp DREB) | probability |
| `orb_share_incl_team_pilot` | pilot credited+team OREB / + opp pilot DREB | probability |
| `orb_given_reboundable_miss` | offensive continuations / reboundable misses | probability |

Candidate: offence and defence shrunk toward the strictly-earlier league
rate (fixed pseudo-counts in `CHANNELS`, never tuned), combined logit-additively
for probability channels and multiplicatively for per-FGA rates. FTA/FGA-type
rates are **not** clipped to [0, 1] and are scored with a Poisson count score
per FGA, not a Bernoulli log loss (a two-attempt trip adds FTA but no FGA).
Control: trailing team-only offence rate, same shrinkage. Modes name the
components used (`offense_defense`, `*_only_fallback`, `league_fallback`,
`frozen_prior_fallback`); in the loaded folds every scored row had both
components after the opening games.

## Pilot support (verified programmatically)

Pilot `event`/`event_actor`/`possession` tables support, and the loader
counts separately with unknowns preserved:

- **Live/dead turnovers**: the opponent steal actor (slot 2) is present on
  18,617 of 33,531 regular-season turnover events in 2021–22 (55%); the rest
  have no steal actor (dead). Team turnovers (null slot-1 player: 1,726
  events) and turnovers in excluded/unresolved possessions
  (`tov_other_status`, 93–140 per season) are their own buckets.
- **Free-throw classes**: raw-archive classes (`bil.models.lebron.luck`
  `raw_classes` on the artifacts named by pilot `source_refs`) classify every
  regular-season FT event in all seven loaded seasons — unknown-class count
  is 0. Technical/flagrant attempts are retained-possession dead-ball points
  (the #552 `classify_final_ft` rule): they enter box FTA/FGA but never
  ordinary trips or possession counts. **Away-from-play/inbound-foul trip
  classification is unsupported** by these feeds;
  `retained_possession_foul_trips` returns `None` by design rather than
  relabelling dead-ball attempts.
- **And-ones, shooting-foul trips and final attempts** are identified by
  raw-archive trip ordinals (`Free Throw 2 of 2` in V2 descriptions, V3
  `subType`/description; attempt == total is final). Attempt 1 starts a
  trip; later attempts continue it regardless of intervening substitutions,
  timeouts or placeholder rebounds, so distinct trips cannot collapse and
  dead-ball events cannot split one. And-one = made FG before a 1-of-1
  trip; shooting-foul trip = no made FG before; made-FG trips of any other
  shape are counted in neither bucket. The loader excludes team rebound
  placeholders after non-final missed attempts from all rebound counts,
  denominators and continuations. It excluded 5,166–6,015 per season.
  All 5,751 cases in 2021–22 were team-only, including 3,873 immediately
  followed by the next free throw. Ordinary-FT ordinal coverage is
  complete in all loaded seasons (orphan/unknown-ordinal attempts: 0).
  The stream adapter mirrors the rules with `classify_final_ft` and raises
  on transitions that would invent a possession/rebound/point.
- **Reboundable misses**: a missed FG (team heaves excluded — 1,088 heave
  shots in Silver 2025–26) or missed final ordinary FT in an accepted
  possession immediately followed by a rebound event inside the same
  possession. Outcome is an offensive continuation only if the offence
  secures the ball and the possession continues; a team rebound ending the
  possession (ball out to the defence) is a defensive outcome. Credited vs
  team-only rebounds are separate subcounts; misses with no following
  rebound stay unknown (0–16 per season); non-final missed FTs are excluded
  from the denominator. Repeated offensive rebounds are continuations of the
  one possession (buckets 0/1/2/3+; ≈28–36k possessions per season have ≥1).

Box-vs-pilot reconciliation over pilot-present team-games (per season):
classed FTA equals box FTA exactly except one 2022–23 team-game (+1);
pilot turnover events (accepted + other-status) equal box TOV except
2022–23 (3 rows, −3), 2023–24 (3 rows, −1) and 2025–26 (1 row, +1);
pilot credited OREB after reboundable misses differs from box OREB by
−77 net over ≈16,900 team-games (unresolved/excluded-possession rebounds).
Pilot-rejected games: 16–50 team-games per season have no pilot counts and
are never headline-admitted.

## Results (absolute rate-error MAE, candidate − control; lower is better)

Walk-forward expanding folds: validate 2021–22 then 2022–23 (history from
2019–20), report Gold 2023–24 / 2024–25 separately and pooled, Silver
2025–26. Intervals: 10,000 Monday–Sunday Eastern-week resamples, seed 535
(#535), whole-game sensitivity stored in the JSON. 25 nonempty weeks in each
single-season fold.

| Fold | tov_rate | ft_rate | ft_conversion | orb_share_box |
| --- | --- | --- | --- | --- |
| 2021–22 (n=2292) | −0.00040 [−0.00083, +0.00006] | −0.00042 [−0.00117, +0.00035] | −0.00014 [−0.00057, +0.00026] | +0.00005 [−0.00028, +0.00040] |
| 2022–23 (n=2276) | −0.00070 [−0.00103, −0.00035] | +0.00003 [−0.00056, +0.00064] | +0.00013 [−0.00013, +0.00040] | −0.00032 [−0.00064, −0.00003] |
| Gold 2023–24 | +0.00001 [−0.00025, +0.00028] | −0.00054 [−0.00110, +0.00003] | +0.00018 [−0.00006, +0.00044] | −0.00013 [−0.00050, +0.00022] |
| Gold 2024–25 | −0.00040 [−0.00066, −0.00012] | −0.00027 [−0.00080, +0.00024] | +0.00001 [−0.00023, +0.00025] | −0.00003 [−0.00032, +0.00027] |
| Gold pooled (n=4507) | −0.00019 [−0.00038, +0.00001] | −0.00041 [−0.00079, −0.00003] | +0.00010 [−0.00007, +0.00028] | −0.00008 [−0.00032, +0.00014] |
| Silver 2025–26 | −0.00043 [−0.00078, −0.00009] | −0.00081 [−0.00131, −0.00033] | −0.00008 [−0.00026, +0.00011] | −0.00013 [−0.00051, +0.00025] |

Component channels (pooled Gold deltas): `ftr_ordinary` −0.00044
[−0.00083, −0.00006], `fouls_drawn_per_possession` −0.00031
[−0.00053, −0.00008], `shooting_foul_trips_per_fga` −0.00016
[−0.00033, +0.00001], `orb_given_reboundable_miss` −0.00017
[−0.00046, +0.00011], `tov_live_share` −0.00035 [−0.00081, +0.00011],
`fta_deadball_rate` −0.00003 [−0.00006, +0.00000], `and_one_per_fga`
+0.00002 [−0.00003, +0.00006]. Calibration-in-the-large (candidate − actual,
pooled Gold): ft_rate +0.010, orb_share_box −0.014, orb_given −0.014,
tov_live_share −0.020, ft_conversion −0.004, tov_rate +0.0003; Silver gaps
are larger (orb −0.023, live share −0.032), consistent with expanding-history
lag, not with a fitting defect (all rules frozen; expanding state). One
admitted Gold team-game has zero FTA and drops out of ft_conversion scoring
(fail-closed, counted in the JSON). Full per-channel log-loss/Brier/Poisson
deltas, calibration bins and mode counts are in the evidence JSON.

## Errata (#602)

The `orb_share_box` candidate published with #555 double-swapped defensive
rebounds: `TeamGameEventRow.dreb` already stores the opponent's DREB
(`build_event_rows` sets `dreb=target.opp_dreb`), but the candidate added
`opp.dreb` — the row team's own DREB — giving own-OREB + own-DREB instead of
own-OREB + opponent-DREB (max |p_candidate − p_true| = 0.0311, mean 0.0089
on Gold). Fixed forward in #602 (branch `codex/m12-602`; the
`orb_share_incl_team_box_oreb` derivative shared the same term). The tables
and evidence above are historical as published and are not rewritten. #566
verdict impact is nil (reviewer-verified with true denominators: beta
+0.0101/+0.0121 vs shipped, Δlogloss −0.0000953 vs shipped −0.0001040; its
outcome denominators already used own-OREB + opponent-DREB).

## Reuse for #556

`expected_event_counts(forecast, possessions=, fga=, reboundable_misses=)`
returns candidate-implied expected counts per denominator (TOV total/live,
ordinary/dead-ball FTA, and-ones, FTM via ordinary, offensive continuations).
Continuations stay inside the supplied possessions/misses — no possession is
created. `fta_box_via_ft_rate` and `fta_ordinary + fta_deadball` are separate
component estimates and need not agree exactly.

## Fixtures

`tests/test_m12_events.py` (21 tests): repeated misses in one possession;
late intentional foul (FT trip, committed foul, no invented possession,
FTA/FGA = 2.0 scored as a rate); and-one + retained technical FT + dead team
turnover; missed-final-FT offensive continuation; zero opportunities;
invalid transitions raise; rate reconstruction from counts; frozen-prior
first game; future/same-day mutation proofs (mutating later or same-day
outcomes leaves earlier/same-day forecasts byte-identical); FTA/FGA > 1
unclipped with Poisson scoring; deterministic seed-535 bootstrap; synthetic
pilot-table loader fixtures, including a real-loader regression with a
placeholder rebound and a substitution between FT attempts, an and-one
final miss and a retained technical FT.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_events.py -q
"$ROOT/.venv/bin/ruff" format --check .
"$ROOT/.venv/bin/ruff" check src tests/test_m12_events.py scripts/m12_events_evidence.py
PYTHONPATH=src "$ROOT/.venv/bin/mypy" src
PYTHONPATH=src "$ROOT/.venv/bin/python" scripts/m12_events_evidence.py \
  --data "$ROOT/data" --output /tmp/m12555/evidence-final.json
```

## Limitations

- The foul rate includes offensive, technical and loose-ball fouls across
  possession statuses. Treat this as a whole-game count rate. The trip
  channel also includes bonus and intentional fouls, so it cannot measure
  shooting-foul pressure in isolation.
- Retrospective date proxies only: pinned historical feeds have no witnessed
  release clocks, so no claim here is a live pregame forecast.
- Away-from-play / retained-possession foul trips are unsupported (None),
  not zero; technical/flagrant dead-ball FTA is the supported retained class.
- An offensive rebound as the possession-final event with
  `end_reason=defensive_rebound` (buzzer secure) is classified defensive by
  the frozen rule; such events are rare and counted in loader diagnostics.
- Seasons before 2019–20 are not loaded in this evidence (history for the
  2021–22 fold is 2019–20/2020–21 expanding); Silver is supported by the
  ADR-0051 pin and its raw V3 classes, heaves excluded from FG misses.
- Defence gains are small and mostly inconclusive at 25 weeks/fold; per
  channel the safe default remains the trailing control until a registered
  prospective claim says otherwise.
