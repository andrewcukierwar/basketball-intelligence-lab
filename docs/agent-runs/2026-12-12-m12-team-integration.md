# Agent run: Team components and offline minutes

- **Date:** 2026-12-12
- **Status:** #584 merged. #585 awaiting final checks.
- **Related issues:** #48, #540, #544, #553–556
- **Branch / commit / PR:** codex/m12-team, #585 against 5307bda

## Objective and authorized scope

Test the component models on earlier information and keep prospective
delivery separate. No collectors, enrollment, release or #44 changes.

## Work completed

#584 merged the #540 delivery rehearsal and offline #544 primary calculations.
Verified the merge matches e8dc78c. This PR integrates pace a9739f8, shooting
5e358f3 and possession events 530e09d. Integration edits clarify the study
notes and add README links. Individual issue handoffs preserve the reruns.

## Key decisions and discoveries

Opus accepted the component code after fixes. Match pace units when
rescaling player signals. Retain rolling pace as the simple baseline.
Prior-season box controls expose drift in unweighted shooting histories.
The league control should accompany team-specific estimates. On 2021–22
data, FT attempt ordinals exclude 5,751 placeholder rebounds including
cases interrupted by substitutions. Keep foul events separate from
ordinary trips and use controls when defensive adjustments are unstable.

## Verification performed

Main virtual environment with PYTHONPATH=src in the corresponding worktrees.
Ruff check, Ruff format --check and mypy src passed on both code trees.
The full python -m pytest -q runs passed with 2,040 passed, 4 skipped on
#584 and 2,113 passed, 4 skipped on the integrated team code. Each had
three warnings. The shooting interpretation and this handoff changed
after the team run. See #585 for final review and hosted Python 3.12 checks.

## Blockers and remaining risks

The replays use historical date proxies. The pace scoring pool covers
88–91% of games. The shooting controls were added after review. These
results support development only. #544 still requires rolling current-season
history, independent timestamps and separate prospective authorization.

## Next actions

Complete #556 against the direct game controls. Preserve the planned
team-rate comparison and separately show the league-rate benchmark.
