# Substitution-split FT-aware v1.1 exposure build (#628)

Build date: 2026-12-13. Builder: `src/bil/data/stint_split_ftaware.py`.
Output: `data/processed/stint-split-v1.1-ftaware/` (gitignored local artifact;
code, manifests' schema and this reconciliation are committed, data is not).
The pinned `data/processed/stint-split-v1-reviewed/` build is untouched.

This is the new-directory follow-up recorded in ADR-0076 and spec v1.1
([specification](stint-split-possession-spec.md),
[December audit](m12-data-remediation.md)): the stored v1 `possession_weight`
is clock-proportional and gives stopped-clock segments zero weight, while the
December replay recomputed FT-aware shares at fit time. This build persists
those shares so downstream studies stop inheriting the zero weight.

## Rule (exact)

`possession_segment` keeps the v1 grain and every v1 column byte-for-value,
and gains one column, `possession_weight_ftaware`:

```
share ∝ exposure_ms + 1000 + 4000 * fta_credited
```

normalised within `(game_id, stream_revision, possession_seq)`, with the v1
equal-split fallback if the normaliser were not positive. `fta_credited` is
the replay's credited count, **not** the segment `fta` column:

- ordinary free throws only (`shot_class = 'ft'`; technical and flagrant FTs
  excluded);
- made FTs credited to the canonical `credited_stint_seq` from
  `score_ledger` (`possession_reason = 'control_possession'`);
- misses credited to the physical stint from `attempt_ledger`;
- the target possession must be an accepted segment possession owned by the
  shooting team.

The +1000 ms base subsumes the v1 zero-clock equal-split edge case: a
possession with all-zero exposure and zero credited FTA still splits equally,
while a zero-clock segment carrying credited FTA now receives mass. The
segment `fta` column instead counts every `ft%` class at the physical stint;
the two counts differ on 432,328 segments (7.58%), mostly because made FTs on
stopped-clock physical stints are credited to the triggering lineup's stint.
Consumers must not substitute `4000 * fta` for `4000 * fta_credited` and
expect replay shares.

Deviation from the replay's union-of-keys construction, quantified not
hidden: the replay adds synthetic rows for credited stints with no segment
row. Keeping the v1 grain excludes those numerators. That affects **5 of
4,648,737 possessions** (2012-13 `0021200503`/194, 2018-19 `0021800067`/98,
2019-20 `0021900507`/131, 2023-24 `0022300918`/56, 2024-25 `0022400883`/188;
the 3 credited-FTA orphan groups, 5 made attempts, are a subset). Everywhere
else the persisted share equals the replay share on the segment rows.

## Reconciliation vs v1-reviewed

All 19 seasons, recomputed from the v1 parquets (per-season values are in
each output season's `manifest.json`; totals below are the top-level
manifest's aggregates):

| Quantity | v1-reviewed | FT-aware v1.1 |
| --- | ---: | ---: |
| Segments | 5,705,050 | 5,705,050 (identical grain) |
| Distinct possessions | 4,648,737 | 4,648,737 |
| Single-segment possessions | 4,038,031 | 4,038,031 (share 1.0, unchanged) |
| Weight sum over all possessions | 4,648,737.0 | 4,648,737 (within float) |
| Max per-possession weight-sum error | 2.2e-16 | 4.4e-16 |
| Segments with changed weight | — | 1,651,950 (28.96%) |
| Segments with unchanged weight | — | 4,053,100 |
| Zero-weight segments | 776,193 | 0 (all now positive) |
| FT-aware mass on formerly zero-weight segments | — | 43,353.37 possession units |

Stopped-clock FTA exposure recovered, both definitions stated:

- **Physical segment `fta`:** 202,497 of the 776,193 zero-weight segments
  carry segment-column FTA totalling 241,548; every one now has positive
  FT-aware weight.
- **Credited FTA (the rule's `fta_credited`):** 19,925 zero-weight segments
  carry 21,184 credited ordinary FTA. The gap between the two rows is the
  point of the replay credit rule: most made FTs thrown at a stopped clock
  are credited to a different (triggering-lineup) stint, and technical/
  flagrant FTs never enter `fta_credited`.

Other ledgers (`stint_ledger`, `attempt_ledger`, `score_ledger`) are
byte-for-byte copies of the v1 files (identical SHA-256). For
`possession_segment` the builder proves the original 19 columns are
identical row-for-row (`EXCEPT ALL` both ways = 0 mismatched rows, every
season) and that row counts match; only the added column differs.

## Direct +/- and minutes-from-split check

Rebuilt straight from the **new build's** `stint_ledger` + `score_ledger`
(player minutes = summed stint durations over `home_players`/`away_players`;
plus/minus = score points signed by the lineup team over the credited stint)
and compared with the official box logs pinned per season (`BOX_PINS`,
hash-verified), restricted to games present in the stint ledger:

| Quantity | Result |
| --- | ---: |
| Player-game rows compared (19 seasons) | 507,496 |
| Derived rows / box rows | 507,496 / 507,496 (none missing either side) |
| Plus/minus max abs diff | **0** (0 mismatched rows, 0 team mismatches) |
| Minutes max abs diff | 3,600 ms (0.06 min) |
| Minutes rows over 2,000 ms base tolerance | 233 (0.046%) |
| Minutes rows over 60 s | 0 |

Tolerance, stated: plus/minus is exact. Minutes use only the pilot's
2,000 ms base; the pilot allowance of +1,000 ms per truncated final-minute
substitution (`bil.data.pilot_check`) is **not** applied per row here, so the
233 base exceedances are listed (worst 10 in the top-level manifest, worst 5
per season) rather than excused. Worst case: 2005-06 game `0020500507`,
player `1739`, derived 1,741,000 ms vs box 1,737,400 ms (diff 3,600 ms).
These are the same truncated-clock effects the pilot check allowances cover;
the independent `scripts/stint_split_validate.py --accounting` rerun on the
pinned v1 build (below) passes all 496 checks with the full allowance.

## Immutability of v1-reviewed

- The builder verifies each v1 season against its own manifest hashes before
  reading it, refuses on mismatch, and re-hashes every source file after the
  season build (`source_unchanged_after_build` in each season manifest).
- Independent sweep: SHA-256 of all **95 files** (19 seasons × 4 parquets +
  manifest) before and after both full builds — byte-identical.
- The validator still passes on v1-reviewed, read-only:
  `stint_split_validate.py --accounting` reports 26 checks for each of the
  18 Gold seasons and 28 for 2025-26 Silver (496 total), every violation
  count zero.

Build runtime (DuckDB transforms over the v1 parquets only; no raw rebuild):
~7.7 s wall for all 19 seasons. Output is 112 MB vs 108 MB for v1-reviewed.
`verify_build(output, source)` re-checks manifests, hashes, row counts,
schema and per-possession weight sums and rejects tampering (tested).

## Manifests

Per-season `manifest.json` (v1 receipt shape plus FT-aware fields) and a
top-level `manifest.json` carry: `version` (`stint-split-v1.1-ftaware`),
source directory, per-file input/output SHA-256, row counts, the rule text,
the reconciliation aggregates above, and the direct-check summary. The
builder refuses a non-empty existing output directory.

## Adoption notes for downstream studies

No consumer code changes in #628. A #547/#548-style study adopts the new
column by reading `possession_weight_ftaware` in place of
`possession_weight` in its fractional-row construction: grain, keys, lineups
and targets are unchanged, but shares change on 1,651,950 segments (28.96%),
so exposure denominators shift relative to studies on stored v1 weights.
Record `version = "stint-split-v1.1-ftaware"` and the column name in the
study's manifest, and treat a v1-weighted rerun as a sensitivity arm rather
than expecting identical numbers. Frozen `model_row` builds are untouched.

ADR-0076's text is unchanged (append-only history): this document is the
follow-up record it anticipated, and a future ADR entry can cite it.

## Reproduce

```sh
PYTHONPATH=src python -m bil.data.stint_split_ftaware \
  --source data/processed/stint-split-v1-reviewed \
  --data data \
  --output data/processed/stint-split-v1.1-ftaware

PYTHONPATH=src python -m pytest tests/test_stint_split_ftaware.py -q
```

`--data` points at the data root holding the pinned raw box snapshots used
by the direct check; `--skip-direct-check` records the check as skipped
instead. The builder refuses to overwrite a non-empty output directory.
