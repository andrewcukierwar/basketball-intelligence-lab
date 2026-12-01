# Bill Mill roster and movement follow-up

The maintainer removed Bill Mill publisher permission as a prerequisite. ADR-0050 records the decision and preserves existing standing-capture and temporal rules. #282 now tracks evidence and source clocks. Branch `codex/bill-mill-roster-evidence` starts at `27e10ef` (#284).

The offline verifier checks exact bytes, all 30 native team envelopes, league, season, plausible roster size, membership uniqueness and four distinct clocks. The four pinned development objects have 522–523 usable members and 26 structurally complete teams each. The original four objects lack project pre-tip receipts. A later one-off December 1 captured version had a local receipt and GitHub timestamp witness before all eight proposed origins, with seven games structurally complete before movements. The source remains outside the prospective #170 join.

Wayback independently preserved a later native movement observation. Decoded bytes are identical to the existing #217 capture even though the original Last-Modified header is newer. Both archives end November 27. Archived HTML shells expose no movement rows. The missing dated/same-day movements, exact pre-tip roster receipts and unresolved names are the binding issues. The next comparison should use registered prospective roster receipts and corroboration through origin.

See the [source audit and replay](../research/epm-roster-source-follow-up.md) and [#282](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/282).

The same PR carries the independently reviewed #283 development fit and a three-game #219 rotation/crosswalk preflight. A combined run with both private historical fixture pins passed 1,003 tests. Ruff and strict mypy passed. The calibration JSON and both #219 aggregate replays reproduced byte for byte.
