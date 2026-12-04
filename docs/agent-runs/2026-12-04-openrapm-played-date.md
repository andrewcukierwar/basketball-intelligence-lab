# M10d played-date replay

The maintainer authorized `game_date < cutoff` on the pinned archives for #340 and #342–#344. Work lives in `codex/openrapm-replay` at `/private/tmp/bil-openrapm-replay`, separate from concurrent work. [Clock and pipeline](../research/openrapm-reference.md)

- Built the canonical event/box bridge and separate O/D adjusted targets, full-input Box Adj line, prior-centered daily ridge, two-layer shrinkage, and staged Parquet and validation runners. Reused the matched DARKO row-capture hook authored for #318.
- The 2022–23 bridge reproduced 79,173 threes, 32,481 regular free throws and 896 technical attempts assigned to retained rows. Review flagged defense alignment, Box Adj age weighting, early prior scales, and stale-cache risks. The rerun uses multiplicative alignment, weighted line donor normals, historical held/blended scales, and a distinct clean cache.
- A first early/late daily smoke fit produced finite ratings and conserved Box Adj credit. It preceded the final donor and target corrections. The v1 development recipe is `/private/tmp/bil-openrapm-run-v1.sh`, cache `/private/tmp/bil-openrapm-replay-v1`, artifacts `/private/tmp/bil-openrapm-replay-v1-output`.
- Required sequence is development materialization, freeze commit, 2023–26 daily and descriptive materialization, matched score, and independent review of results. Published ratings can enter only after freeze for agreement under applicable terms.
