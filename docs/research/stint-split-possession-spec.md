# Substitution-split possession specification v1

Registered for #493 and #494 before scoring. Source the pinned Gold archives and the
2025–26 Silver archive used by M11. Build into a new directory and retain input
manifest and output hashes. Frozen possession and model-row artifacts are read-only.

## Accounting

The grain of `possession_segment.parquet` is
`(game_id VARCHAR, stream_revision INTEGER, possession_seq INTEGER, stint_seq INTEGER)`.
For each accepted possession, intersect its half-open event sequence range with the
same-period canonical stints. Keep every nonempty intersection, including those at
a stopped clock. Carry game date and season type, offense and defense team IDs,
home and away lineup IDs, and the clipped start and end sequences. The clock interval
starts at the previous event's elapsed clock bounded by the period start and ends
at the last event in the possession. Intersect that interval with the stint clock
interval to obtain `exposure_ms BIGINT`. Allocate `possession_weight DOUBLE` in
proportion to milliseconds within the possession. If their sum is zero, split
equally across its segments. Each segment has one stint unit for descriptive counts.

Store each control point at its canonical `credited_stint_seq` where that stint
intersects the destination possession. Credit from a stint outside that possession
stays visible in the ledger and is included in the possession target, with no
fabricated lineup overlap. Follow canonical scoring credit for FT trips and score
corrections. Count every recorded FT and field-goal attempt at the event sequence
where it occurred, including misses. Keep technical and other unassigned points in
the ledger at their credited stint without allocating a possession unit to them.

Keep the full stint ledger keyed by game, stream revision and stint sequence with
canonical clock intervals and lineup IDs. Link score allocations by credited stint
and attempts by physical event stint. This preserves minutes outside possession
intervals and retains team score and official plus/minus credit. Preserve
unresolved and excluded events as accounting diagnostics. Every accepted game must
pass the existing pilot checks against pinned box inputs, plus coverage checks for
sequence, point, shot and weight conservation.

## Model and advancement

Use one target per possession with lineup columns weighted by segment shares.
Fit the baseline on frozen single-lineup rows, with common chronological pre-2023
training cutoffs and ridge scaling by row-count ratio as in #164. Evaluate the two
fits on common stable and full-game keys (realized lineup exposure in both arms),
report the playoff slice and paired game-clustered 95% intervals, and require each
interval's upper bound to be at most zero to advance. Compare full-exposure and
stable denominators on identical event numerators, and matched 3P/FT luck baselines
by lineup disposition. Publish a negative result if predictive validation fails,
even if the accounting denominator is suitable for features.

Entry-only assignment ignores players who enter mid-possession. Clock fractions
can give zero weight to a substituted lineup that takes a free throw. #164 tried
event shares on matched coverage to address the latter, with all arms evaluated on
realized event exposure. Mixed MSE improved, but stable (+1.95 [−0.25, +4.25]) and
playoff (−0.74 [−9.90, +7.83]) results missed the advancement gate. Event shares
also trailed clock shares on mixed MSE (+0.233 [0.0013, 0.467]). Scoreless MSE rose
by 680.73 against stable, so mixed gains alone are insufficient evidence that
event weighting generalizes. These comparisons do not isolate FT credit as the
cause. [Held-out results](multi-lineup-heldout-results.md)
