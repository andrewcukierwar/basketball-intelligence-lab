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
