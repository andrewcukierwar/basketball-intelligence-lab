# Agent run: xPM methodology specification and ADR-0056 (#351)

- **Date:** 2026-12-07
- **Status:** Reviewed. Independent re-review of `643c245` found no blockers.
- **Related issues:** #351 (parent #350; unblocks #352–#355)
- **Branch / commit / PR:** `claude/issue-351-xpm-spec`, from `origin/main` `d5e90dd`; first commit `560d7cf`, review fixes in the following commit. Not pushed and no PR.

## Objective and authorized scope

Write the source-linked xPM specification, unknowns register, architectural exit gate and preregistered #355 evaluation, plus an ADR on the use of published xPM values. The work is documentation only, with no code or data changes and no fetches. The sources were the method page text (taken from the site's JS bundle) and the live-test protocol, both retrieved by the lead on 2026-12-07.

## Work completed

- `docs/research/xpm-methodology.md`:
  - sources and estimands;
  - pipeline §3.1–3.9: panel, luck, game-state RAPM, the 20-rate box and demographic prior, in-season components, stack, centering, forecast layer, degenerate cases;
  - inputs, data periods and feasibility;
  - the unknowns register (13 items) and the exit gate;
  - rules for published values;
  - the §7 preregistration.
- `docs/DECISIONS.md`: ADR-0056.

## Key decisions and discoveries

- **Original choices, each with at most one alternative:**
  - `foul_state` (pre-possession, period ≥ 4, ≤ 60 s left, offense leads by 1 to 10) vs `foul-wide`;
  - the garbage-time covariate vs `gt-weight`;
  - the 20 box rates (13 `box-v1` + 7 new);
  - NNLS stack on margins weighted by #39 expected minutes vs `stack-poss`;
  - `overlap-load` (per-100 load excess) vs `overlap-cos`.
- **Review fix B1.** X2's −1.70 B2B was fit on 2016–26, so it now enters only the forecast layer of the arms that use it. Every pre-2023 fit (stack, home edge, γ, native game-view head) uses a jointly fitted b̂. `b2b-refit` and `b2b-off` replace only the forecast-layer b.
- **Rejected for leakage or label reasons:** X2's 0.0197 home edge (averaged over 2021–26) and its −3.82 fill (an xPM output).
- **Infeasible:**
  - injury-list minutes redistribution, because there are no historical pregame injury lists;
  - substitution-split possession segments, because that needs a new possession build.
- **Code reuse limits:**
  - `multiseason` refuses 2025–26, so the garbage-time rule is restated with a parity test.
  - `#307`'s crosswalk covers only 2018–25 careers, so #353 must extend it.
- **Post-freeze diagnostic.** Downloading from the origin site is permitted (robots.txt allows it). This departs from ADR-0054's archive-only route, and the terms of use are unverified.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q -k "doc or link or decision"` | Pass (7 passed, 1 skipped), after the review fixes |
| `uv run ruff format --check .` | Pass |
| Independent review of `560d7cf` | Ran (requested by the lead); B1 and nonblocking items addressed in the follow-up commit. Focused re-review of `643c245`: no blockers left |

## Blockers and remaining risks

- The site's terms of use are unverified.
- Compute for weekly RAPM refits across five arms is estimated, not measured. A 14-day thinning fallback for ablation arms is preregistered.
- The `RookieAttributes` coverage before 2018 is unknown until #353 measures it.

## Next actions

- #352 (luck-adjusted targets) and the box and demographic half of #353 can start.
- Push and open a PR when authorized.
- Then #352 (luck targets and controls) and the box and demographic half of #353 can start.
