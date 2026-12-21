# v10 reproduction and timing audit (#766)

`retrospective_exposed`, `prospective_claim: false`. Protocol and reference pins:
[m12-frontier-protocol.md](m12-frontier-protocol.md).

## Reproduction

`sub13_v10_eval dev` and `stress` were rerun in a detached worktree at the scored commit
`3236c12` with the pinned inputs.

| Check | Result |
| --- | --- |
| Development scores against the sealed record | maximum difference 0; same selected mode |
| Stress decision against the sealed record | maximum numeric difference 0; `offline_advance` |
| Stress predictions | byte-identical, `d11127f8…` |
| Keys and outcomes | 3,680 regular-season games |
| v10 combined RMSE | 13.7058 |
| Controls (Ten / Ten + Return / matched) | 14.0959 / 13.8930 / 13.8952 |

## Coverage and fallbacks

Per-season ledger reasons (team-games) are in [m12-v10-audit.json](m12-v10-audit.json).
Across 2021-22 to 2025-26, 87 team-games are `missing_team`, 22 `tip_changed` and 2
`no_ledger_game`; SDV reports cover all but 11 of 6,140 games. A fallback keeps the earlier-only
rotation with no report adjustment. `sdv_current_impact` has a snapshot 0–6 days old for
every game.

## Provenance findings

The timing table is in section 4 of the protocol. The material points:

1. **Report stamped at the origin.** In most games (824–1,081 per season) the selected
   official report carries a printed time equal to T−30. The publication clock is all that
   survives, so the research score assumes immediate delivery. This is the largest
   approximation for any live claim.
2. **Later ESPN tips.** The ESPN tip minus 30 minutes was later than the first printed
   origin in 23 games; the loader takes the earlier of the two, so no later report enters.
3. **Retrospective releases.** What was checked, and what cannot be:
   - **#684 ratings:** all 1,367,875 rows have `residual_fit_through` before their origin and
     `as_of_date` not after it. The loader takes the latest origin on or before game day.
   - **`sdv_current_impact`:** the loader fails on any row with `last_game_date >= as_of`.
     Only one 2026 release exists, so revision history **cannot be audited**.
   - **Roster events:** all 9,485 rows are `capture_bound`, 9,459 captured more than 30 days
     after their effective date, and none has a time of day. Their use before a game rests
     on the effective date alone (ADR-0040), not on proof that they were public then.
   - **Arm exports:** every export and the replay cache match the #349 freeze digests, and
     for all ten arms no snapshot on any 2021-22 to 2025-26 game day is dated after that day
     (`arm_exports` in the audit, with carried days). OpenRAPM and parquet rows are also
     rejected when their fit reaches the cutoff. The **replay-cache arms store only an
     as-of date**, not a row-level `fit_through`, so their fit chronology rests on the frozen
     as-of replay code and cannot be re-audited from the artifact. Treat it as **Inferred**.
   - **Player bio and box data:** later captures. Source revisions cannot be excluded.
4. **Exposure.** 2021-22 to 2025-26 were inspected across ten iterations. Reported
   intervals and p-values are nominal.

v10 is the pinned research reference. It is not adopted and not enrolled.
