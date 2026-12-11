# Issue #497 handoff — stint-split ledgers for `regular_season_continuous`

Objective: emit `stint-split-v1` ledgers (possession_segment/stint_ledger/attempt_ledger/score_ledger) regular-only for 2002, 2003, 2011, 2013 from the #490 continuous registration, without touching the SHA-pinned expanded cohort. See `docs/research/issue-497-stint-split-continuous.md`.

Work done (branch `codex/issue-497-stint-split-continuous`, worktree `bil-wt-497`):

- `src/bil/data/stint_split.py`: `regular_season_sources()` from the SHA-pinned continuous registration (pin shared with `continuous_inputs`); `continuous_box_pin`/`continuous_box_paths` expose the registration-local box pins (2002 has no global `BOX_PINS` entry — see Decisions); optional `season_types` scoping in `materialize`/`verify` via `scoped_games` (all four ledgers) with fail-closed LEFT JOIN classification in scoped `verify`; `build_season` takes the scope explicitly, refuses empty/mismatched scope, receipt stamps `season_types` (+ `cohort` in regular mode); `--regular-continuous` CLI flag (default expanded build unchanged). Lazy `continuous_inputs` import keeps the RAPM stack out of `canonical_views`/`raw_context` consumers.
- `scripts/stint_split_validate.py`: `--regular-continuous` for accounting/diagnostics; scoped ledger-preservation, box totals (002 prefixes / accepted regular games, box files via `continuous_box_paths`), receipt-stamp check; results carry `season_types`.
- `tests/test_stint_split.py`: scoped-materialize synthetic (playoff game excluded from every ledger; unscoped verify refuses), unknown/empty-scope refusal, unclassifiable-possession fail-closed regression (deleted `game`/`game_stream` rows), registry/registration-local-box-pin/expanded-disjointness, tampered-registration refusal.

Verification (Experimental, this run):

- Emission into main-checkout `data/processed/stint-split-v1-issue490/` for all four seasons; `verify()` passed per build. Score-ledger counts equal registration `score_reconciliation` counts; diagnostics `stable` equals registered usable rows.
- Validator accounting: 26/26 zero violations ×4. Diagnostics: box FTA/FG3A exact matches ×4.
- `pytest tests/test_stint_split.py tests/test_continuous_inputs.py` green; full suite `pytest -q`: 1663 passed, 4 skipped (includes the live freeze-record tests, which pass because no frozen-closure file is modified); ruff check/format (`ruff check .`) and `mypy src` clean.
- Independent review: pending at handoff time / see PR.

Decisions/tradeoffs:

- Scoping implemented in `materialize`/`verify` (not `canonical_views`) so existing `canonical_views`/`raw_context` callers (`bil.features.pbp`, `features_v2_validate.py`) are untouched; `raw_context` stays both-types internally and is filtered at emission.
- `BOX_PINS[2002]` deliberately NOT added globally (deviation from the #490 A7 sketch): `BOX_PINS` lives in `luck.py`, which is inside live freeze-record code closures (bpm-freeze-v3 et al., #505 live tests require record==tree). A global pin + loader guards touched six frozen files and failed `test_live_v3_freeze_record_matches_head_code_and_repo_inputs`; fixing that properly needs freeze rebinds across model families, out of scope here. The 2002 pin instead lives in the already SHA-pinned continuous registration (`continuous_box_pin`), cross-checked against `BOX_PINS` for 2003/2011/2013. Full local pytest also surfaced this — the reverted files are byte-identical to origin/main and the freeze test passes again.

Discoveries:

- `_verified_tables` works unchanged on `issue-490-rows-v1` row sets; derived manifests carry the pilot `output_artifacts` shape.
- Scoped `verify` join order matters: the sums `LEFT JOIN ... USING` must precede the `game_stream` scope join or DuckDB reports ambiguous `game_id`.

Blockers: none. Artifacts are private/local as with prior stint-split builds; counts/digests are in the research doc.

Next: independent review, then draft PR (do not merge; issue -> `state: in review`). Follow-ups for #498/#489 are separate worktrees/branches.
