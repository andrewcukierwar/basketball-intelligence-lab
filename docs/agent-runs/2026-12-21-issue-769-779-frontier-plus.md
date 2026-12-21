# Ten Plus families and the Frontier 2.0 ensemble

- **Date:** 2026-12-21 · **Issues:** #769–#779 (parent #764)
- **Branch:** `claude/issue-769-778-frontier-plus`

## Done
- Shared Plus engine, forty prespecified variants, development-only selection.
- Nine families advance, EPM+ retains its replica; five blends, ridge locked.
- Results: `docs/research/m12-frontier-plus.md`, `m12-frontier-ensemble.md`.

## Decisions and failed approaches
- A 4,000-possession update penalty degraded every EPM variant. It was replaced by 16,000
  from the prior-variance formula; the four runs are disclosed as extra trials.
- The penalty change breaches the equal budget for EPM and was informed partly by stress data,
  so the unamended forty-variant search was also run for all families and is reported beside it.
- Ensemble development forecasts choose each member walk-forward (review finding).
- The layer does not rebuild any replica's estimator; several issue-specific ideas stay untested.

## Verification
`ruff`, `mypy src` and the new tests pass. All runs `retrospective_exposed`, no market input.

## Private outputs
`/Volumes/Mini SSD/bil-frontier-out/{plus,779}/` (predictions and as-of ratings).

## Next
#780–#782 (BIL Pure), then #783.
