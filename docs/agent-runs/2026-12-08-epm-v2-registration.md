# Agent run: EPM v2 registration (#438), and the #441 receipt fix alongside it

- **Date:** 2026-12-08
- **Status:** Awaiting review
- **Related issues:** #438, #441, #44, #348
- **Branch / commit / PR:** `claude/issue-438-epm-v2-protocol`, PR #442

## Objective and authorized scope

The maintainer asked for #438 and #441.

- **#441** is urgent. The private #44 shadow job had missed 2026-12-07 and 2026-12-08 because FreeTSA was down. It was fixed in the private `#44` checkouts, which have no remote; see the #441 issue comment and the private handoff `box-shadow-44/docs/agent-runs/2026-12-08-tsa-fallback-441.md`.
- **#438** is a multi-stage research program. This run delivers acceptance criterion 1 only: the preregistered protocol.

## Work completed

- Added `docs/research/epm-v2-protocol.md`. It registers:
  - the 70-configuration space (prior × decay × #215 penalty pairs);
  - daily development folds for 2021–23, with every input dated before 2023-07-01;
  - a staged selection: a block penalty screen, then daily finalists against a v1 replay, then the isolated #218 cold toggle;
  - the promotion gate and the playoff and K0 guardrails;
  - the input audit, capacity budgets, tests and the freeze and outer plan.
- No code was written, and nothing was fitted or scored.

## Key decisions and discoveries

- **Staging.** No daily pipeline has ever run on 2021–23; earlier development used eight block folds. A full daily grid would need about 28k career-size fits, at about 2.5 s each by #215's preflight. The staging keeps the issue's grid while fitting the compute budget. This is flagged in the PR for the maintainer.
- **Dated Skills priors.** #148's dated Skills SPM fits exist for 2021–23. Daily as-of Skills feature values for 2021–23 have not been shown to be reproducible, so the input audit decides whether the Skills arm is available. #148 itself found Skills slightly worse than raw on the 2021–23 blocks (+0.120 MSE [−0.598, +0.812]).
- **ADR numbering.** ADR-0059 is used by #395 (PR #440), so the freeze decision will be ADR-0060.

## Verification performed

| Check | Actual result |
| --- | --- |
| Independent Opus review of PR #442 | Requested; see the PR for the outcome |
| Code checks | Not applicable (documentation only) |

## Blockers and remaining risks

- **Stage-2 compute.** Up to 12 h of wall time on one worker is a projection from #215's preflight, not a measurement.
- **Skills arm.** Daily Skills reproducibility for 2021–23 is unverified.

## Next actions

1. Resolve review findings on PR #442 and merge once CI passes, so the registration is in effect.
2. Build the input audit (`epm-v2-inputs-v1.json`) and the capacity preflight in new `bil.models.epm` modules. Check every freeze code hash before committing.
3. Run stage 1, then stage 2 in the background, then the freeze, ADR-0060 and outer validation as the protocol specifies.
