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
equally across its segments. Each segment has one stint unit for descriptive counts. Its BIGINT columns
`control_points`, `fta` and `fg3a` count matched credit and physical attempts.

Store each control point at its canonical `credited_stint_seq` where that stint
intersects the destination possession. Credit from a stint outside that possession
stays visible in the ledger and is included in the possession target, with no
fabricated lineup overlap. A made FT follows its canonical same-period, same-clock triggering lineup if the
shooter was on court, with the physical event lineup as fallback. Keep canonical
same-clock corrections made to reconcile box plus/minus. Technical and flagrant
FT credit is ledger-only in the canonical target. Count every recorded FT and field-goal attempt at the event sequence
where it occurred, including misses. Use pinned V2 shot descriptions and V3
`shotValue` for 2/3 classification, and the canonical retained
shot and free-throw events. Report observed-versus-box discrepancies explicitly. Track V3 team heaves separately. Keep technical and other unassigned points in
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
Use the 2019–20 through 2022–23 pinned canonical seasons and the R1–R4 and
playoff refits in 2021–22 and 2022–23 from the [W2
protocol](rapm-lineup-exposure-protocol.md). The 2025–26 Silver season participates
only in accounting. Use 4,000 / 8,000 offense / defense penalties and the
existing 2,000-draw paired bootstrap in `bil.models.rapm.multiseason`.
Fit the baseline on frozen single-lineup rows, with common chronological pre-2023
training cutoffs and ridge scaling by row-count ratio as in #164. Evaluate the two
fits on common stable and full-game keys (realized lineup exposure in both arms),
report the playoff slice and paired game-clustered 95% intervals, and require each
interval's upper bound to be at most zero to advance. Compare full-exposure and
stable denominators on identical event numerators, and matched 3P/FT luck baselines
by lineup disposition. Publish a negative result if predictive validation fails,
even if the accounting denominator is suitable for features.

Entry-only assignment ignores players who enter mid-possession. #110 entry and
clock-fractional fits raised pooled regular-season MSE by +1.16 and +0.90. The
playoff increases were +20.68 and +21.15. Both increased training exposure without
rescaling penalties, and the scoring pool contained only stable opportunities.
The v1 accounting weights deliberately retain #110's clock scale, including zero
weight for a stopped-clock lineup. The new evaluation changes row-coverage and
penalty matching while preserving canonical FT attribution in a separate ledger.
[Lineup exposure results](rapm-lineup-exposure.md)

#164 tried
event shares on matched coverage to address the latter, with all arms evaluated on
realized event exposure. Mixed MSE improved, but stable (+1.95 [−0.25, +4.25]) and
playoff (−0.74 [−9.90, +7.83]) results missed the advancement gate. Event shares
also trailed clock shares on mixed MSE (+0.233 [0.0013, 0.467]). Scoreless MSE rose
by 680.73 against stable, so mixed gains alone are insufficient evidence that
event weighting generalizes. These comparisons do not isolate FT credit as the
cause. [Held-out results](multi-lineup-heldout-results.md)

## December follow-up diagnostic

The historical follow-up adds a pooled versus segment-target contrast
on the original keys and keeps the registered advancement rule. The
luck replay uses the same admitted attempts for each evaluation arm.
Made ordinary free throws and threes follow the canonical control
credit. Misses must be physically assigned to an accepted possession
owned by the shooting team. The calibration compares all recorded
ordinary attempts in accepted games with the restricted admitted
history. Training history expands from 2019–20, and includes an event
only after both its observed date and game date. The score window is
2021–22 and 2022–23. Prior league shooting rates supply unsupported
shooters. A sensitivity run uses the existing LEBRON priors of
24.11 free throws and 242.61 threes. See the [audit results](m12-data-remediation.md).
