# Agent run: LEBRON decomposition and specification (#46, #313)

- **Date:** 2026-12-03
- **Status:** Awaiting review
- **Related issues:** #46, #313. #314–#318 were created in this run.
- **Branch / commit / PR:** `claude/issue-313-lebron-spec`. The PR is linked from #313.

## Objective and authorized scope

The maintainer asked for research into LEBRON, a plan to replicate it, and GitHub issues to match, with no code. The maintainer then supplied the BBall Index pages for #313 and decided to replicate both the 2020–22 and 2026 versions and to store published values for comparison.

## Work completed

- **GitHub:** decomposed #46 into #313–#318 and removed `scope: roadmap` from it, because ADR-0051 already authorized the work. Posted the research summary on #46.
- **`docs/research/lebron-methodology.md`:** replaced the placeholder with the full specification. It covers sources, the two versions, each pipeline step with provenance labels, BIL inputs and clocks, the unknowns register, the published-values rules and the preregistered #318 evaluation.
- **ADR-0052:** records the two reference configurations, the role proxy's evidence class and the published-values policy. Added a BBall Index row to the `docs/data-sources.md` rights ledger.

## Key decisions and discoveries

- **Previously unread sources, now Documented:**
  - Read the full-size source images, which turned these into Documented values: the boxPIPM coefficients (S5), PIPM combination weights, the Wins Added formula, and Medvedovsky's 27-row padding table (S7).
  - The RAPM procedure is Ryan Davis' tutorial (S8, commit `0082864`): stint rows weighted by possessions, `RidgeCV` with λ ∈ {0.01, 0.05, 0.1}.
- **2026 changes:** decay RAPM, soft GMM roles and separate offense and defense box models are documented only for the WNBA. Their NBA adoption is Inferred, which is why both configurations are kept.
- **Luck adjustment:** Goldstein's offense and defense rules conflict at possession level. They are resolved by variant A, `goldstein-split`, which fits offense and defense coefficients from separate targets. The alternatives are registered as variants B, C and N.
- **Unknowns:** the exact "tweaked" luck adjustment, per-archetype padding values, the decay half-life, role thresholds, centering and the restatement policy.
- **Published ratings:** they come from `/api/`, which robots.txt disallows, so capture is a manual maintainer export.

## Verification performed

| Check | Actual result |
| --- | --- |
| Source reads | S1–S4 are maintainer-supplied. S5–S7 text and full-size images were read directly. S8 was read through the GitHub API. |
| BBall Index terms, `/lebron-box-prior/` | Not read: client-rendered |
| Code checks | Not applicable: documentation only |
| Independent review | A fresh Opus reviewer confirmed every transcribed number and found five text blockers: the team adjustment, the luck-adjustment readings, #313 coverage, downstream issue conflicts and the ADR dating. All were fixed, and the downstream issue bodies were rewritten. Re-review is on the PR. |

## Blockers and remaining risks

- Before the first capture of published values, the maintainer must confirm that the BBall Index terms permit it.
- The role proxy (#315) is the largest gap between this replication and the original.

## Next actions

#314 and #315 can start in parallel. #318 should use #305's corrected folds, merged in #310.
