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
`no_ledger_game`; SDV reports cover all but 16 games. A fallback keeps the earlier-only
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
3. **Retrospective releases.** Ratings, `sdv_current_impact`, roster events, player bio and
   box data are later captures or rebuilds of earlier information. Row-level clocks are
   earlier-only, but revisions to source values cannot be excluded.
4. **Exposure.** 2021-22 to 2025-26 were inspected across ten iterations. Reported
   intervals and p-values are nominal.

v10 is the pinned research reference. It is not adopted and not enrolled.
