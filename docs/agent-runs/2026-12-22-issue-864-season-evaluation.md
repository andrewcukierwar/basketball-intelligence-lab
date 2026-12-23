# Agent run: freeze and evaluate the M12 candidates on 2026-27

- **Date:** 2026-12-22
- **Status:** Completed, reviewed by Astra 6.3 (approved)
- **Related issues:** #864 (follows #861, feeds #865 and M13)
- **Branch:** `claude/issue-864-season-2026-evaluation`

## Objective and authorized scope

Freeze v10, BIL-Joint, BIL-Joint Context and the #843 totals, forecast 2026-27 to date, score once and choose what runs live.

## Work completed

- `m12_live_season.py`: one build for every candidate, with receipts and a check against each sealed run.
- `m12_season_2026.py`: freeze, seal, score, player ratings and the fixed choice. `m12_season_2026_market.py`: betting-line diagnostic, run afterwards.
- [Protocol](../research/m12-season-2026-protocol.md), [freeze](../research/m12-season-2026-freeze.json), [hashes](../research/m12-season-2026-sealed.json),
  [report](../research/m12-season-2026-results.md), [record](../research/m12-season-2026-results.json), ADR-0101.

## Key decisions and discoveries

- **`joint_context` and `full` totals selected.** This sample does not separate the candidates; the preferred order decided.
- v10's six outside ratings have no 2026-27 feed, so it runs on its other two families.
- v10 can count a box score from before a player's first usable possession once a later game is loaded. Nine early box scores this season are left out.
- Against the closing line the model did worse than in any of the six earlier seasons compared.

## Verification performed

| Check | Actual result |
| --- | --- |
| Rebuild against sealed 2021-22 to 2025-26 forecasts | v10, joint, joint_context, pure, minutes, skill rates: gap 0.0. `scorers`: 0.0000005, the saved file's rounding |
| Build cut at December 3 against the full build | 324 games, none changed (largest gap 6e-14), for v10, BIL-Joint, BIL-Joint Context, both totals heads, minutes and all shared features. Run after scoring, on the frozen source tree `6a4b8538` |
| Order of work | Freeze and protocol commit, build, seal commit `72842d68`, one scoring run |

## Blockers and remaining risks

- Ten weeks of games: few clusters, wide intervals. Not a live test.

## Next actions

- #865: run the choice live. Installing it needs the maintainer's approval.
