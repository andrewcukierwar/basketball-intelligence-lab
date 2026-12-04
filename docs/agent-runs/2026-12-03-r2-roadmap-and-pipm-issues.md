# Agent run: Update R2 project plan and create M10b PIPM issues

- **Date:** 2026-12-03
- **Status:** Completed
- **Related issues:** #328–#333 (`M10b` PIPM), #335–#339 (`M10c` BPM 2.0), #340–#344 (`M10d` OpenRAPM), #46, #47
- **Branch / commit / PR:** `PR #334` (`1263149` on `main`), follow-up branch `antigravity/link-m10c-m10d-issues`

## Objective and authorized scope

1. Research feasibility of the 13 candidate NBA impact models (original 5 + 8 additional) against BIL's canonical public-data warehouse.
2. Update `docs/PROJECT_PLAN.md` to record the approved 9-model R1/R2 roster, sequencing around an `M11 v1` shared benchmark gate, architectural-replication guardrails for xPM / PULSE / ARC-LOKI, and explicit exclusion of RPM, xRAPM, RAPTOR, and PREDATOR.
3. Build out GitHub issues for `M10b — PIPM replication` following BIL's standard milestone, label, dependency, and falsification conventions.

## Work completed

- Updated `docs/PROJECT_PLAN.md` (v0.2, 2026-12-03) on isolated worktree branch `antigravity/r2-roadmap-project-plan` (without touching the main checkout on `claude/issue-315-lebron-roles`):
  - Updated header status, §3 program table, §8 R2/R3 roadmap and dropped-model exclusions, §9 milestone table (`M10b`, `M10c`, `M10d`, `M11 (v1)`, `M11a`, `M11b`, `M11c`, `M11 (final)`), §10 long-term success criteria, and §11 primary references.
- Created GitHub milestone **#15: `M10b — PIPM replication`** and 6 issues:
  - `#328`: `[M10b] Deliver an independently validated PIPM reference` (parent tracking issue)
  - `#329`: `[M10b.1] Write the source-linked PIPM methodology specification and pin the reference estimand`
  - `#330`: `[M10b.2] Build player-level luck-adjusted on/off (O/D-On/Off) and on-court (O/D-AVG) ratings`
  - `#331`: `[M10b.3] Build boxPIPM prior, second-stage PIPM combiner, team adjustment and Wins Added`
  - `#332`: `[M10b.4] Validate PIPM chronologically against LEBRON, DARKO and EPM with component ablations`
  - `#333`: `[M10b.5] Capture archived published PIPM snapshots for post-freeze agreement diagnostics` (`scope: optional`)
- Created GitHub milestone **#16: `M10c — BPM 2.0 replication`** and 5 issues (`#335` parent; `#336` spec, `#337` implementation, `#338` chronological validation, `#339` optional manual Basketball-Reference arithmetic audit), wired with native sub-issues and `blocked_by` prerequisites (`#337` ← `#336`; `#338` ← `#337`; `#339` ← `#336`, `#337`).
- Created GitHub milestone **#17: `M10d — OpenRAPM replication`** and 5 issues (`#340` parent; `#341` spec pinning MIT commit `06f3845590f87897cc3d2535ccaf6880ec9bfc4d`, `#342` feature panel + RAPM labels + player-grouped LightGBM `box_prior` + `Box Adj`, `#343` `prior_rapm` + `prior_shrink` + reference outputs, `#344` chronological validation + stage ablations), wired with native sub-issues and `blocked_by` prerequisites (`#342` ← `#341`; `#343` ← `#341`, `#342`; `#344` ← `#343`).
- Linked `#335` and `#340` in `docs/PROJECT_PLAN.md`.
- Wired GitHub native sub-issues (`#329`–`#333` under `#328`) and native `blocked_by` relationships (`#330` ← `#329`, `#314`; `#331` ← `#329`, `#330`; `#332` ← `#331`; `#333` ← `#329`).

## Key decisions and discoveries

- Preserved existing `M9`, `M10`, `M11`, `M12`, `M13` milestone numbers/IDs by adding suffixed R2 milestones (`M10b`–`M10d`, `M11a`–`M11c`) so existing issue and document references remain unbroken.
- Scoped PIPM faithfully to Jacob Goldstein's (2018) two-stage estimated-RAPM architecture (`O/D-On/Off` + `boxPIPM` + `O/D-AVG` + BPM-style team adjustment + Pythagorean Wins Added), reusing `#314` luck-attempt extraction without conflating PIPM with LEBRON's 10-player RAPM solve.
- Kept `#329` unblocked so PIPM specification work can begin immediately without waiting on `#315` roles.

## Verification performed

| Check | Actual result |
| --- | --- |
| `git -C /private/tmp/bil-r2-roadmap diff docs/PROJECT_PLAN.md` | Pass — verified all 6 targeted edits and `#328` cross-reference |
| `gh issue list --milestone "M10b — PIPM replication"` | Pass — verified 6 issues (`#328`–`#333`), labels, sub-issues, and `blocked_by` links |
| Main working tree isolation check (`git status` in `/Volumes/Mini SSD/code/basketball-intelligence-lab`) | Pass — `claude/issue-315-lebron-roles` untouched |

## Blockers and remaining risks

- None for this planning/issue milestone. `#330` waits on `#314` (PR `#327`, currently in review) for shared luck-attempt extraction helpers.

## Next actions

- Begin `#329` (`[M10b.1]` PIPM spec), `#336` (`[M10c.1]` BPM 2.0 spec), or `#341` (`[M10d.1]` OpenRAPM spec) in parallel with ongoing M10 LEBRON work (`#314`–`#318`).
- After `M11 v1` (#47) is scoped, build out GitHub issues for the Phase 3 frontier architectural replications (`M11a` xPM, `M11b` PULSE, `M11c` ARC/LOKI).
