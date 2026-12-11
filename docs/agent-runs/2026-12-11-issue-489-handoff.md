# Issue #489 handoff — pregame starters, injury severity/DNP, eval-only closing lines

Objective: close the oracle-minutes gap (#170) with (1) confirmed pre-tip lineups, (2) structured injury severity + DNP ledger, (3) eval-only closing odds, (4) prospective ablation. See `docs/research/issue-489-pregame-availability.md` for verdicts, ceilings, and falsification.

Work done (branch `codex/issue-489-pregame-data`, worktree `bil-wt-489`, 4 commits + review-fix commit):

1. Severity (`5372905`): `PlayerStatus.reason` captured (single-line + wrapped joins), deterministic `classify_injury_reason` tiers, CLI severity counter. #170 behaviour untouched.
2. Appearance (`19a55b3`): `bil.data.appearance` pure ledger `played/dnp_cd/inactive_injured/not_on_roster/unknown` under declared precedence; contract enum amended.
3. Capture + market (`defdf0e`): `pregame-lineups` job in `local_capture` (ESPN scoreboard→summary, strictly-pre-tip fetches only, 0444 objects/UTC receipts, post-tip skipped+recorded), `parse_pregame_lineups` + `lineup_join_coverage`; launchd template (600s interval) + installer label/runtime; `bil.data.market_eval` segregated strictly-pre-tip closing-line store with manifests.
4. Harness + guard + docs (this commit): `bil.models.availability_489_eval` (predeclared-arm scorer, paired cluster bootstrap, closing diagnostic, experimental severity/starters constructors, fail-closed clock validation); `tests/test_market_eval_lineage.py` AST/path guards; research doc; contracts amendment.

Verification:

- New suites: test_availability_report (severity table/reason capture/wrapped join), test_appearance (precedence matrix), test_pregame_lineup_capture (fake fetcher: window filter, post-tip skip, 0444, market receipt), test_market_eval (details-derived spread, pre-tip guard, unknown-tip/naive refusal, round-trip), test_market_eval_lineage, test_availability_489_eval (exact MAE/diagnostic values, determinism, future-append invariance, clock validation).
- Installer dry-run renders all three plists, installs nothing.
- Existing availability/local-capture/audit suites pass; ruff check/format and `mypy src` clean. Full suite `pytest -q`: 1747 passed, 4 skipped.
- Independent review: cycle 1 found 5 blockers (wrapped-join misattachment, fail-open lineup guard, market sign fallback, guard evasion, Achilles precedence) + major suggestions; all fixed with regression tests. Cycle 2 re-review: APPROVE, no blockers (residual inf-minutes/clock-wrapper hardenings applied in the same fix commit).

Key decisions/tradeoffs:

- **No live claims.** ≥95% join rate and the 50–100-game ablation are prospective by definition; this change ships capture paths, guards, and the scorer, and documents ceilings (announcement latency vs 10-min polling, origin re-registration needed since starters/closing postdate #170's tip−30 origin, experimental unregistered arm constants). Falsification path (paid Tier-1 evaluation) preserved.
- ESPN odds parser is defensive/verbatim-first; home-spread derivation labelled by basis. Unknown-tip and post-tip captures are rejected, never stored.
- Appearance precedence declared in code+contract; `dnp_cd` is the residual rostered-no-minutes category with report evidence carried on the row.
- Market store is a separate module/store root; only capture + the #489 evaluator may touch it (AST/path guard tests fail any training import).

Discoveries:

- `PlayerStatus` previously discarded the printed reason entirely (only team markers/errors used it) — severity was impossible without this capture fix.
- Wrapped two-line reasons were detected and skipped; joining them onto empty-reason players is a contained post-pass (paired fragments only).
- local_capture runtime on the mini is a single-file copy list — installer updated to include `market_eval.py`.

Blockers: none for the code PR. Live validation blockers (maintainer installs launchd job; weeks of captures; protocol registration) are documented in the research doc.

Next: independent review, then draft PR (do not merge; issue -> `state: in review`). Follow-ups: register prospective protocol, install lineup/market capture on Mac mini, measure join/coverage, run ablation over ≥50–100 games.
