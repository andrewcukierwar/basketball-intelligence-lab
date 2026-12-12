# M12 initial implementation checkpoint · #48

## Objective and scope

Start the BIL v1 roadmap under the contract merged in #575 (ca8940a).
Keep the existing benchmarks and live studies frozen. No enrollment,
collection, deployment or production forecast changes.

## Integration and decisions

- `codex/m12-foundation`, PR #582 at bc86692, combines #542 (368e1d5),
  #552 (dcd81ca) and #563 (423949d). Opus 5.5 High reviewed those three
  component heads independently and approved them after fixes.
- `codex/m12-development` at 49ad651 combines #536 (b5bf7ce), #537
  (ef57cf2), #538 (34b75c9), #539 (319fcfb) and #543 (e2c01f0) on that tree.
  Use the PRs for final head reviews and required checks. Opus usage limits
  interrupted review of #537, #538 and #539 before integration.
- GitHub requires the latest base for required checks. Group disjoint changes
  for CI and retain each component's commit history. Verified with
  `git diff <component> <integration> -- <component paths>` that all 36 paths
  are disjoint and byte-identical to their issue heads.
- Historical data only supports a proxy for the first minutes screen. On
  108,875 of 122,701 direct transitions the candidate was active. The
  candidate reduced mean absolute entry-share error by 0.00525. This is
  preliminary evidence about substitutions, with no prospective claim.

## Verification and follow-through

- On the combined tree, `ruff check .`, `ruff format --check .`, `mypy src`
  and `python -m pytest -q` passed. 1,980 passed, 4 skipped, 3 warnings
  (CPU detection and NumPy correlation on constant inputs).
- Using each issue's documented command with fresh temp outputs, the lead
  reproduced the M11 regular-season margin MSEs (194.16896247 / 207.76355698),
  24,304 base games and 10,042 overlapping matchups, 46,016 admitted pace
  rows, zero witnessed pregame crews, and the #543 screen before and after
  support rounding safeguards (identical JSON via `cmp`).
- Fresh postgame builds matched the archived and refreshed content hashes.
  Five of 342 games lack verified clock evidence. The snapshot replay
  reproduced 0/33 November strict successes, 15/26 in a historical scenario
  on timely schedules and 5/8 strict on December 1. Post-origin schedule
  revisions cannot reopen a freeze.
- Follow #540 for delivery rehearsal. #544 needs rolling current-season
  stints, witnessed availability, a separate scorer, registration and
  independent review. Keep referee inputs out of forecasts and require
  two admitted sides for the shared pace comparison in #553.

## Resumed integration · #583

- #582 merged at 45c6663 after independent integration review and CI. Merged
  current main into the #583 branch. The development checkpoint b40987e
  includes follow-ups 4be2147 (#536), 0387d2e (#537), 34b75c9 (#538),
  e072997 (#539) and efb7683 (#543).
- Hosted run 48937043868 exposed a context-file lookup failure with the
  installed package. Reproduced and fixed it in e960bc2, then pinned the
  full logical fixture against two independent replays. Both replays
  verified 216 checks to 3.64e-12. See the #536 handoff for the installed
  test commands. The anchor intentionally rejects numerical byte drift.
- Replaced raw bronze counts with accepted games, separated retrospective
  selection from witnessed inputs, tightened scenario labeling and added
  a supplied-stream prospective join. No new data or registration.
- On b40987e, `ruff check .`, `ruff format --check .`, `mypy src` and
  `python -m pytest -q tests/test_m12*.py tests/test_postgame_verification_538.py tests/test_availability_role*.py`
  passed (136 tests). Reran `scripts/m12_coverage.py` on the private pins
  with a fresh output path. The 24,304/10,042 intersection evidence held.
  See #583 for exact head verification, remaining review and hosted checks.
