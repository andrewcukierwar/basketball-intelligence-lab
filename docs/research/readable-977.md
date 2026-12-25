# Readable M15: prior seasons and pre-tip test (#977)

Fixed before the multi-season comparison. Keep the [#975 estimator](pressure-974.md)
unchanged, including team effects, five features, weekly expanding fit and 0.001 ridge.
Report all regular-season games in the #974 panel from 2020–21 through 2025–26, pooled
and by season. Use 2018–20 for warm-up. Report 2026–27 separately (already seen).
Compare margin RMSE to v1 on identical games, using the same paired week bootstrap as
#974. Reproduce the archived Dec 25 projected gaps and 451 forecasts before scoring.
Retrospective diagnostic only; neither selection nor promotion evidence.

Forward: keep the first private record per game made **before scheduled tip** on each
manually sampled slate, at the same refresh and with the same rotations as JALEN v1.
Skip started games; no backfill, no forecast revisions, no automatic jobs. Report lead
times and coverage; these are not necessarily T−30. Compare signed home margins with
confirmed schedule finals at the end of the regular season. No production changes.
A local timestamp is not independent proof of time. No market or EPM inputs.

## New challenger: Taper (#978), fixed before its later scores

On the 5,995 development games (2020–21 to 2024–25), readable minus v1 was
+0.026 RMSE. This rose to +0.113 on 1,474 games from season day 130 onward
(worse in all five seasons). Restoring v1 context to readable brought the late
gap down to +0.038. Use the corrected v2 player model and keep the incumbent's
playoff and rotation context at full strength throughout. Give readable half
the forecast through team game 30 and reduce that linearly to zero by game 60.

- C = `joint_context - joint` in unrounded home points. v2 already includes C.
- N = runner's pregame average team game number; w = `clip((60-N)/60, 0, 0.5)`.
- Taper = `v2 + w * (readable + C - v2)`. No fitted weights or outcome updates.
- Explored v2, v3, context, phase splits and six tapered mixtures with varying
  shrinkage toward v1. This one had the best pooled development RMSE (−0.028 vs v1).
- Grade once vs v1 and v2 for 2025–26 and the 451 confirmed games of 2026–27,
  separately and pooled (same week bootstrap). Compare to the close and EPM only
  after freezing predictions. Both later seasons have been seen for the inputs;
  these are exploratory diagnostics, not independent tests. No switching mixtures.
- Include a Taper margin in a forward record only when that exact runner refresh's
  paired v2 forecast was already available. Keep the original first-sample rule.

## Results, December 25

**Keep JALEN v1.** Readable was worse on four of the six earlier seasons. Taper
improved the current retrospective sample, but its later seasons combined were
essentially tied with JALEN. Neither challenger beat the close. Lower margin RMSE
is better; differences below are challenger minus v1. Intervals resample weeks in
pairs, 10,000 draws, seed 535. They **do not** account for model selection.

| Season | Games | JALEN v1 | Readable | Difference |
| --- | ---: | ---: | ---: | ---: |
| 2020–21 | 1,080 | 13.774 | 13.742 | −0.032 |
| 2021–22 | 1,230 | 13.449 | 13.521 | +0.072 |
| 2022–23 | 1,230 | 12.472 | 12.517 | +0.045 |
| 2023–24 | 1,230 | 13.576 | 13.646 | +0.070 |
| 2024–25 | 1,225 | 13.522 | 13.491 | −0.031 |
| 2025–26 | 1,225 | 13.859 | 14.003 | +0.144 |
| **Prior seasons** | **7,220** | **13.443** | **13.489** | **+0.047 [0.007, 0.086]** |
| 2026–27 to Dec 23 | 451 | 14.174 | 14.116 | −0.058 [−0.133, 0.021] |

| Taper study | Games | v1 | v2 | Taper | Difference vs v1 [95%] |
| --- | ---: | ---: | ---: | ---: | ---: |
| Development | 5,995 | 13.356 | 13.334 | 13.328 | −0.028 [−0.053, −0.004] |
| 2025–26 | 1,225 | 13.859 | 13.872 | 13.875 | +0.016 [−0.021, 0.057] |
| 2026–27 to Dec 23 | 451 | 14.174 | 14.157 | 14.126 | −0.047 [−0.085, −0.002] |
| **Both later** | **1,676** | **13.944** | **13.949** | **13.943** | **−0.001 [−0.031, 0.031]** |

For 451 games Taper trailed the closing spread (14.029) by 0.097 [−0.121, 0.308].
On the 436 with EPM: Taper 13.836, readable 13.827, v1 13.886, close 13.742, EPM
13.548. EPM's captures are retrospective, not verified before tip. Same [coverage
and limitations](pressure-974.md) as #974. Ten weeks and previously seen samples
are poor grounds for claiming an edge, even when one interval excludes zero.

[Readable results](readable-977-results.json) · [Taper and benchmarks](taper-978-results.json)

## Reproduction and forward use (private inputs only)

Protocol `73ccbb9e`, historical code `d1f6e2e8` (rechecked byte-for-byte), Taper
lock `d19b5b1f`, scored code `f2440351`. Use #974's trusted `RUN`, `FINAL`, `GAPS`,
`READABLE`, `LINES` and `EPM` and the Dec 25 `NIGHT` under the private v3 `nights`.
`ARCHIVE` is the frozen forecasts.json with the #975 v2 archive hash. Preserve a copy:
the lab can replace this file on refresh. Use fresh private output directories.

```sh
python -m bil.evaluation.readable_977 "$RUN" "$NIGHT" "$GAPS" "$READABLE/margins.json"
python -m bil.evaluation.taper_978 "$RUN" "$NIGHT" "$ARCHIVE" "$TAPER"
python scripts/pressure_974_benchmarks.py "$FINAL" "$RUN/schedule.parquet" "$LINES" "$EPM" --taper "$TAPER"
python -m bil.evaluation.readable_shadow_977 "$ROOT" "$LAB/nights" "$PRIVATE_OUTPUT"
```

The last command is manual, for the 2026–27 regular season. Use only trusted local
runner and lab files. `ROOT` holds the latest verified export; `LAB` also has the
`recorded` tree. Use the **same** private directory outside the repo for all runs.
Only a complete pair of sources is eligible, so v1, v2, readable and Taper always
share the refresh. If the v2 archive is not yet ready, no arm is saved. Retry when
ready. Coverage logs include errors during sampling after opening an edition.
Records cannot be replaced. Exclude date or team changes (including postponements)
at grading. Missing earlier schedule finals stop the run except 0022600189 (#974).

The private lab's `f_games.py` writes `R_v2.pkl` from the same V2 object it projects
for the v2 head, then adds `joint_context − joint` exactly once. The replay checks
team, date and unrounded v1 parity. The forward path verifies the edition's source
receipts, pairs by the named night and refresh and hashes the lab inputs. Snapshot
chronology and lab file origin still rely on the local producer, not signed lineage.
The archive's `written_utc` is self-reported.

[First record digest](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/977#issuecomment-8078773062):
23:13:47 UTC on Dec 25, two games recorded, three started games skipped. Recorded
106 and 256 minutes before scheduled tips; the underlying refresh was as of 22:08 UTC.
This checks the workflow, not forecast accuracy. No job or production setting changed.

**Subsequent authorization:** after the first manual sample the maintainer approved a
local private [scheduled recorder](readable-980.md) (#980). The underlying forecasts,
first-record rule and public site are unchanged.
