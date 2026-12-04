# Agent run: Update R2/R3 project plan and create M10b, M10c, M10d, M11, and M11a issues

- **Date:** 2026-12-03
- **Status:** Completed
- **Related issues:** #328–#333 (`M10b` PIPM), #335–#339 (`M10c` BPM 2.0), #340–#344 (`M10d` OpenRAPM), #47 & #346–#349 (`M11` cross-model benchmark), #350–#355 (`M11a` xPM), #46
- **Branch / commit / PR:** `PR #334` (`1263149`), `PR #345` (`85f7611`), follow-up branch `antigravity/link-m11-and-m11a-xpm`

## Objective and authorized scope

1. Research feasibility of the 13 candidate NBA impact models against BIL's canonical public-data warehouse.
2. Update `docs/PROJECT_PLAN.md` (v0.2, 2026-12-03) to record the approved 9-model R1/R2 roster, sequencing around an `M11 v1` shared benchmark gate, architectural-replication guardrails for xPM / PULSE / ARC-LOKI, and explicit exclusion of RPM, xRAPM, RAPTOR, and PREDATOR.
3. Build out GitHub milestones, issues, native sub-issues, and native `blocked_by` dependencies for `M10b` (PIPM), `M10c` (BPM 2.0), `M10d` (OpenRAPM), `M11` (shared benchmark harness under `#47`), and `M11a` (xPM).

## Work completed

- Updated `docs/PROJECT_PLAN.md` (v0.2, 2026-12-03) via isolated worktrees without disturbing the main checkout (`claude/issue-315-lebron-roles`):
  - Updated header status, §3 program table, §8 R2/R3 roadmap and dropped-model exclusions, §9 milestone table (`M10b`–`M10d`, `M11 (v1)`, `M11a`–`M11c`, `M11 (final)`), §10 long-term success criteria, and §11 primary references.
  - Linked all created tracking issues (`#328`, `#335`, `#340`, `#47`/`#346`–`#349`, `#350`).
- **Milestone #15 (`M10b — PIPM replication`):** Created `#328` (parent) + `#329`–`#333` (spec, player-level luck-adjusted `O/D-On/Off` & `O/D-AVG`, `boxPIPM` + combiner + team adjustment + Wins Added, chronological validation, optional archive capture); wired native sub-issues and `blocked_by` (`#330` ← `#329`, `#314`; `#331` ← `#329`, `#330`; `#332` ← `#331`; `#333` ← `#329`).
- **Milestone #16 (`M10c — BPM 2.0 replication`):** Created `#335` (parent) + `#336`–`#339` (spec, implementation + VORP, chronological validation, optional manual Basketball-Reference arithmetic audit); wired native sub-issues and `blocked_by` (`#337` ← `#336`; `#338` ← `#337`; `#339` ← `#336`, `#337`).
- **Milestone #17 (`M10d — OpenRAPM replication`):** Created `#340` (parent) + `#341`–`#344` (spec pinning MIT commit `06f3845590f87897cc3d2535ccaf6880ec9bfc4d`, feature panel + RAPM labels + player-grouped LightGBM `box_prior` + `Box Adj`, `prior_rapm` + `prior_shrink` + reference outputs, chronological validation + stage ablations); wired native sub-issues and `blocked_by` (`#342` ← `#341`; `#343` ← `#341`, `#342`; `#344` ← `#343`).
- **Milestone #12 (`M11 — Cross-model benchmark`):** Updated `#47` (parent) and created `#346`–`#349` (unified protocol/adapter contract, shared evaluation harness & paired-bootstrap scorer, `M11 v1` 6-model gate, `M11 final` 9-model comparative study); wired native sub-issues and `blocked_by` (`#347` ← `#346`; `#348` ← `#347`, `#46`, `#328`, `#335`, `#340`; `#349` ← `#348`, `#350`).
- **Milestone #18 (`M11a — xPM replication`):** Created `#350` (parent) + `#351`–`#355` (spec, FT+3PA+25% 2PA luck targets & game-state/garbage-time controls, ~20 box + demographic/draft/height prior & 90-day/60-day rolling features, future-margin-tuned stack + roster-overlap & −1.7 B2B game-forecast layer, M11 validation & ablations); wired native sub-issues and `blocked_by` (`#352` ← `#351`, `#314`; `#353` ← `#351`, `#352`; `#354` ← `#352`, `#353`; `#355` ← `#354`, `#347`).

## Key decisions and discoveries

- Preserved existing `M9`–`M13` milestone IDs by adding suffixed milestones (`M10b`–`M10d`, `M11a`–`M11c`).
- Verified `bbstats/openrapm@06f3845` (MIT) directly via GitHub API to capture its shipped `Box Adj` teammate credit reallocation and `prior_shrink` within-/between-team post-fit shrinkage, separating `openrapm-descriptive` (leave-one-season-out) from strict point-in-time `openrapm-asof`.
- Confirmed BIL already has dated `RookieAttributes` (`birth_date`, `height_inches`, `draft_year`, `pick`, `known_as_of`) in `src/bil/models/darko/rookie_prior.py` (`#307`), which `M11a` xPM reuses directly.
- Kept `#346`–`#347` (the M11 shared evaluation harness) unblocked by Phase 1 model completions so the harness can be built in parallel immediately.

## Verification performed

| Check | Actual result |
| --- | --- |
| `PR #334` independent review (`flash`) + CI (`2/2`) | Pass — merged as `1263149` |
| `PR #345` independent review (`flash`) + CI (`2/2`) | Pass — merged as `85f7611` |
| GitHub milestone, issue, sub-issue, and `blocked_by` creation (`#328`–`#355`) | Pass — all milestones (`#15`–`#18`), sub-issues, and dependencies created cleanly |
| Main working tree isolation check (`git status` in `/Volumes/Mini SSD/code/basketball-intelligence-lab`) | Pass — `claude/issue-315-lebron-roles` untouched |

## Blockers and remaining risks

- `#330` (PIPM on/off) and `#352` (xPM 2PA luck targets) wait on `#314` (PR `#327`, currently in review) for shared luck-attempt extraction helpers.

## Next actions

- Ready to start immediately (zero blockers): `#329` (`[M10b.1]` PIPM spec), `#336` (`[M10c.1]` BPM 2.0 spec), `#341` (`[M10d.1]` OpenRAPM spec), `#346` (`[M11.1]` M11 benchmark protocol), and `#351` (`[M11a.1]` xPM spec).
- When ready, build out matching milestone/issue sets for `M11b` (PULSE) and `M11c` (ARC / LOKI) and link them as `blocked_by` prerequisites of `#349` (`[M11.4]`).
