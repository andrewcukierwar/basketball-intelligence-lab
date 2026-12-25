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
