# Agent run: severity tiers for common unclassified injury reasons

- **Date:** 2026-12-22
- **Status:** Completed, pending merge
- **Related issues:** #721 (follows #710 and #489; before the #704 repin)
- **Branch / commit / PR:** `claude/issue-721-severity`

## Objective and authorized scope

The maintainer asked for declared mappings before the December 31 freeze, with no tuning on evaluation games, tests on real printed reasons
and before/after tier counts.

## Work completed

- A second set of rules in `availability_report.py`, used only when the first set finds nothing. ADR-0094 lists each mapping, its reason and
  what stays `unknown`.
- Tests on reasons printed in the #55 snapshots.

## Key decisions and discoveries

- On 333 snapshots (27,600 rows), `unknown` falls from 7,286 to 1,640. No row leaves a tier it already had.
- The live #170 job does not use severity, so its forecasts do not change. It also runs the main checkout's code, which was not touched.
- `m12_rehearsal` hashes this file when it runs, so its synthetic digests change. The #704 repin must run after this merge.
- `box_appearance` will now label ESPN reasons such as a fracture `inactive_injured` instead of `unknown` in new builds.

## Verification performed

| Check | Actual result |
| --- | --- |
| Every row's old and new tier compared | 5,646 moved, all from `unknown` |
| Full tests, ruff, mypy | Pass |
| Review by GPT-6.3 Astra (medium) | Two findings, both fixed: some partial-tear wordings counted as major (none occur in the snapshots), and the ADR missed #793's use of the tiers. Not re-reviewed |

- **Private outputs:** `bil-frontier-out/721/rows.json`.

## Next actions

Before the December 31 repin, the main checkout needs updating to `main`.
