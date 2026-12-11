# Issue #498 handoff — `v3_home_undetermined` box-home fallback

Objective: diagnose why the V3 home vote fails on `0020300001` and `0041300173`, add a deterministic box-derived home fallback behind the same hard checks, prove previously accepted games unchanged. See `docs/research/issue-498-v3-home-fallback.md`.

Work done (branch `codex/issue-498-v3-home-fallback`, worktree `bil-wt-498`):

- Root cause (Experimental): pre-2020 V3 `scoreHome/scoreAway` are `(0,0)` on most rows and reset after scoring rows; each reset drop is a single-side change that votes against the next row's actor. `0020300001`: 2 spurious votes → away share 10/12 = 83.3% < 90%. `0041300173`: 3 spurious votes → home share 18/21 = 85.7% < 90%. Majorities agree with the box in both.
- Fix in `rebuild_game` (`src/bil/data/pilot_v3_events.py`): `derive_home is None` + designated box home → trust box; undesignated/invalid → quarantine as before; confident contradiction → `v3_home_conflict` as before. All five V3 sources inherit via the shared function. `EVENT_SOURCE_VERSION` unchanged (fallback only fires where old code always quarantined).
- Tests: `test_box_home_fallback_when_running_scores_are_inconclusive` (flat scores, undesignated refusal, split-vote fallback).

Verification (Experimental, this run):

- Pre-fix single-game `v3v2` trials: both games quarantined `v3_home_undetermined`.
- Post-fix: `0020300001` accepted (final/periods/subs matched); `0041300173` quarantines `unresolved_starters` downstream only.
- Controls `0020300002`, `0021300001`: accepted pre- and post-fix; parquets byte-identical except `ingested_at` (game/game_stream). Pre-fix control builds used a scratch copy of `src` with HEAD's `pilot_v3_events.py`.
- Suites green: test_pilot_v3_events, v2slots, r4, pre2020 vocab, schema inventory, test_pilot; freeze-validation suites (bpm/pipm/pulse/xpm/lebron validation) pass. Correction (PR #518 review): `pilot_v3_events.py` is ACTIVELY hashed by the pulse freeze — `pulse-freeze-v1.json` (left byte-identical as the historical record pinned by `m11-final-freeze.json`, ADR-0072) and the live `pulse-freeze-v2.json` emitted by PR #512 (#508, ADR-0073), on which this PR is stacked so a single v2 covers both `pilot_v3_events.py` changes (this PR appends amendment #5 to v2). Full suite `pytest -q`: 1671 passed, 4 skipped. Ruff/mypy clean on touched files.
- Independent review: pending at handoff time / see PR.

Decisions/tradeoffs:

- Box fallback chosen over repairing vote logic (ignoring decreases): the latter changes `derive_home` everywhere and risks accepted-game changes; the fallback is inert for vote-decided games by construction and matches the issue objective.
- No provenance label for fallback-accepted games (no channel exists in `rebuild_game`); noted as limitation/follow-up in the research doc.

Blockers: none. No playoff recovery claimed (per #498): the other eleven #490 quarantines are unaffected.

Next: independent review, then draft PR (do not merge; issue -> `state: in review`).
