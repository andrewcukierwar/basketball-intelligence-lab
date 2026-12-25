# Pressure: a challenger to JALEN v1 (#974)

**Original / Experimental, retrospective_exposed, prospective_claim: false.** 2026-12-25.
Locked after development, before grading either later season. All these seasons have been
reported on by previous projects. The incumbent is the nightly `joint_context` T−30 replay,
not v10 or the shadow v3. No changes to the live runner.

## Selection and test

- Development: seasons starting 2018–24, grading 2020–24 by expanding earlier-season fits.
  The search inspected about 140 single features, grouped and pooled ridge regressions,
  depth-three CatBoost (10/30/100 iterations), alternate clocks, shot luck targets and
  half-lives from 2 to 250 days. Selected on development outcomes. Expect optimism.
- Lock **one** primary, all four columns below. Report two ablations (first two, last two)
  for explanation only. No switching, including on a loss. Test separately on 2025–26
  and 2026–27 through Dec 23, on all completed regular-season games with a v1 replay.
  The 2026–27 fit includes 2025–26. Exclude the runner's future placeholders.
- Recommend a forward shadow test only if margin RMSE improves in both, the pooled
  paired 95% upper bound vs v1 is negative and pooled win log loss does not rise.
  No adoption on replay. Report MAE and paired RMSE differences using 10,000 resamples
  of whole ISO weeks, seed 535. **After** writing private predictions, compare current
  season with DraftKings close, then both with the available EPM margins on matched
  games. No outside forecast may enter the model or decisions.

## Model

Regular-season history starts in 2018–19. Update after each entire game date. This assumes
prior dates' box, hustle and play-by-play are available, not that timely receipts exist.
For each team use:

1. Own minus opposing attempts with #946 estimated clock ≤7 seconds.
2. Own minus opposing three-point makes above 36% of attempts. Like (1), exponentially
   weight previous games with two-day half-life and divide by the sum of weights plus eight.
3. Mean minutes over the player's last ten appearances within 120 days (fallback: today's
   projection), weighted by projected minutes / 48 and summed over the team.
4. Screen assists from #946 hustle above the running league rate per minute, including
   the day of the observation in that rate. Use #936 box minutes, missing counts zero.
   Accumulate excess and minutes with 130-day half-life; per 36 with 400 prior minutes
   at zero excess. Weight as in (3).

Home minus away. Divide by earlier-season population SD plus 1e−6, no centering, clip
at ±4, ridge with penalty 3000 and no intercept on actual home margin less v1. Add the
prediction to v1 and 0.12 times the change to its win logit per #868. The shot-clock
estimator's delays were set on 2026–27 events, **not** outcomes for this test; even the
measurement process isn't a historically witnessed feed. See [limitations](shot-clock-946.md).

**Before grading, data correction.** The first later run stopped on the schedule check,
before computing changes or scores. The runner used 82–93 for 0022600432. Only that label
out of 9,960 differed from the M15 box. Require the schedule to confirm the actual 96–104
margin (−8) and use it for everyone. It is on the last date; no prediction changes.
