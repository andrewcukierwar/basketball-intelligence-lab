# Agent run: #248 retrospective tracking shrinkage registration

- **Status:** Drafted; no archive execution, outcome read, fit, score, web request, or GitHub mutation.
- **Related:** #248 under #221; frozen #216 refresh audit and #38/#169 tracking comparison.

## Work completed

Added [`docs/research/defensive-tracking-shrinkage-protocol.md`](../research/defensive-tracking-shrinkage-protocol.md). It fixes the #216 retrospective evidence boundary and inferred 2025–26 commit-dated sensitivity, preserves an empty strict as-of tier, and registers the raw box, matched unshrunk and shrunk arms, and one descriptive recency arm. It specifies denominator-weighted rates, fixed pseudo-exposure shrinkage, explicit missing/fallback accounting, low-exposure coverage, leakage checks, bounded gates, and fit/score separation.

## Verification and boundaries

Read `AGENTS.md`, #216's audit/handoff, #38's protocol/handoff, and the frozen box-SPM protocol. Verified the new document is documentation-only and contains no code, data, outcome, or GitHub changes. No tests were needed for this registration draft. Commit was not attempted in accordance with the requested no-GitHub-mutation scope.

## Next action

Independent review should check the exact eligibility/tier language and shrinkage constants/gates. Archive execution remains separately gated by #216 approval; this draft makes no prospective claim.

The draft now pins the primary scope to #38's historical folds, gives concrete pseudo-exposures and score gates, preserves #216's rate units and missingness semantics, and records official pregame outcomes as unavailable for the early chronology. The late tiers are deferred.
