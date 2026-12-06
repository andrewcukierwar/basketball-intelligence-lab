# Agent run: PIPM methodology specification (M10b.1)

- **Date:** 2026-12-06
- **Status:** Completed after independent review, pending merge
- **Related issues:** #329 (parent #328). It unblocks #330 and #331. #333 stays blocked.
- **Branch / commit / PR:** `claude/issue-329-pipm-spec`

## Objective and authorized scope

The maintainer split the work into parallel tracks: Claude on M10b (PIPM, #328–#333) and Codex on M11 (#346, #376, #347). Two hands-off rules apply:
- Claude does not edit `src/bil/models/lebron/`.
- Codex owns `src/bil/evaluation/`.

#329 is the spec-first step. It pins the estimands, clocks, unknowns and the #332 preregistration before any fitting.

## Work completed

- `docs/research/pipm-methodology.md`: the full specification, with every claim labeled Documented, Inferred, Original, Experimental or Unknown.
- `docs/DECISIONS.md`, ADR-0054:
  - `pipm-classic` (S5's coefficients) is the reference, and `pipm-refit` is the Experimental arm.
  - The zero-PIPM-label policy.
  - No capture is authorized.
  - The forecasting estimand uses prior-season carry.
  - Frozen LEBRON code is read-only.

## Key decisions and discoveries

- **Shrinkage was missing from earlier summaries.** Re-reading S5 (retrieved 2026-12-06 with curl) found two documented shrinkage steps that the LEBRON spec did not record:
  - the components are multiplied by √(MP/3936)
  - the totals are regressed toward −1.7 (offense, over 350 minutes) and −0.3 (defense, over 450 minutes)
- **S6's arithmetic conserves the team total.** Off-court points are the team total minus the adjusted on-court points. This is verified for offense, and implied for defense by S6's "8.6" and "7.3" figures.
- **S6 rounds at intermediate steps.** The #330 fixture therefore pins its stated intermediates rather than recomputing from raw inputs.
- **Luck rates use the model-row ledger, not box logs.** Under PIPM's conservation identity, the ledger mismatch #382 found would bias On/Off.
- **The #332 possession predictor is fixed now:** LEBRON `classic`'s `recent:30` level, with no PIPM-specific selection.

## Verification performed

| Check | Actual result |
| --- | --- |
| Independent review (fresh Opus Explore subagent, high effort) against S5/S6 text, #329 criteria and the LEBRON docs | Round 1: 8 blockers. Round 2: 6 resolved, 2 partly open (fixture rounding, team-level luck target) and 1 new (unshrunk box-only). The lead fixed those 3 after round 2; they were not re-reviewed a third time. |
| Recomputed S6's Kawhi arithmetic (reviewer and lead) | Matches S6 within its rounding, as the fixture now pins |
| Inputs named in the spec exist (`lebron-luck-v4` attempts and rows with `season_type`; `BOX_PINS` 2003–2025) | Pass |
| `uv run ruff check .` | Pass (docs-only change) |

## Blockers and remaining risks

- The spec's readings of the √(MP/3936) form, the team-adjustment target and the early-season carry are labeled and ablated in #332, not settled.
- #333 needs a capture route approved by the maintainer.

## Next actions

- Claude: #330, the player-level luck-adjusted On/Off and AVG in `src/bil/models/pipm/`, then #331.
- #332 waits for #331. It should use Codex's M11 scorer if that has merged, and the freeze record names the harness.
