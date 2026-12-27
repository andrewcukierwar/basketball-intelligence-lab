# December 27, 2026 · APEX v3 (`apex-m16-v3`) Tracked Downstream Runner, Live T-0 Tipoff & 2027 Pre-Registration

**Approved by Opus 5.6 (`619d3a63`, plus 1-string manifest path fix in `preregistration.py`); ready to merge on green CI.** Branch `feat/apex-v3-runner-tipoff-prereg` · PR #998 · `Relates to #996` ·
[Issue #996](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/996) ·
[APEX v3 report](../research/apex-m16-v3-runner-and-prereg.md) ·
[ADR-0144](../DECISIONS.md#adr-0144--apex-m16-v3-tracked-downstream-runner-live-t-0-tipoff-rescoring-totalsplayoffs-study-and-2027-prospective-pre-registration)

## Work done & Opus 5.6 Blocker Remediation

1. **Stand-in slate protection & real-finals `2026–27` rescore (Blocker 1):**
   - Added `runner.read_live_slate()` parsing `season/extension.json` (`slate.games`) so unplayed stand-in games are flagged `is_standin = True`, have copied outcomes nulled before rolling features/counters, and are excluded from box logs, H2 training (`np.isfinite(y)`), and H4 updates.
   - Re-ran `apex_daily_run.py tipoff-replay` against `nightly-20261227T153806Z` (`--max-game-date 2026-12-26`, `standin_unplayed_games: 0`) fixing Dec 23 `0022600432` partial box (`82–93 -> 96–104`) and all 8 Dec 26 stand-ins (`0022600438`–`0022600445`), and added a real-finals Erratum to `apex-m16-v2-2026-27.md` and `ADR-0143`.
   - Real-finals `2026–27` results: RS Totals (`n = 460`) `v3` `17.8100` vs. `v2` `17.8507` (`−0.0407`), Close `17.6858` (`+0.1242`), Open `18.3095` (`−0.4995 [−0.776, −0.241]`), bias `+0.61` vs. Close `+0.62`; RS Margins (`n = 459`) `APEX + JALEN v1` `14.2271` (`−0.0475` vs. `JALEN v1` `14.2746`), `APEX H2` `14.2293` vs. Close `14.1161` and Open `14.2850`.
2. **M12 v2 re-pin validation & denominator window gates (Blocker 2):**
   - Imported `validate_repin_record`, `REPIN_EARLIEST`, and `REPIN_PIN_KIND` read-only from `bil.evaluation.m12_preregistration_v2`; rejects baseline-as-repin, Dec 15 rehearsal pins, and short denominators (`window_games < 500`, `window_weeks < 13`, baseline `!= 725/15`).
3. **Consistent pre-registration protocol & 19-file module pinning (Blocker 3):**
   - Replaced contradicting `no_window_outcome_refits` with `no_human_or_spec_changes_from_window_outcomes: True` + `scheduled_causal_rolling_updates`, removed un-runnable 2027 `004` Playoff study, pinned all `19` tracked APEX/CLI/JALEN-v1/signing files, added `--last-inspected-date`, and explicitly documented `upstream_dependency_boundary`.
4. **Live `seal-day` & `live-tipoff` CLI subcommands (Blocker 4):**
   - Wired `seal-day` (`seal_daily_slate` with real `tip_utc`, per-game `--game-id`, T-30 wave `--max-lead-minutes`, `--skip-tipped`, and mandatory finite `h2_*`, `apex_total`, `jalen_v1_margin`/`prob`, and `apex_ens_v1_margin`/`prob` on every sealed game) and `live-tipoff` (`rescore_live_lineups_file` with strict `enforce_live_freshness=True`, per-game error isolation on malformed lineups, `load_day_player_lookup()`, and optional `--jalen-t0-dir`), plus atomic temp-dir RFC 3161 signing (late signature leaves zero unsigned file), `t30_closure_err_total`/`t0_closure_err_total` in receipts, and validated `--last-inspected-date < 2027-01-01`.
5. **Issue #996 scope (`Relates to #996`, Blocker 5):**
   - Kept Issue #996 open for rebuilding upstream `stage41a` `minutes_v2` with `v4` coaches and tracking upstream `stage41a`–`stage42` builders in `src/bil`.
   - Reported observed vs. forward-carried coach coverage (`98.91%` observed, `318` forward-carried team-games) in `manifest.json`, fixed 4-season RAPM labeling + `FileNotFoundError` on missing panels, persisted `hl_days` (`600/365/240`) sweep in `dev_totals_and_playoffs_sweep.json`, and persisted real FreeTSA dry-run under `/Volumes/Mini SSD/bil-nextgen-out/apex_v3_replay/prereg-dryrun/20261227T162707Z-dryrun`.

## Verification

- `PYTHONPATH=src pytest -q tests/test_apex.py tests/test_market_eval_lineage.py` -> `14 passed` (including stand-in `read_live_slate`, atomic late-signature refusal, `rescore_live_lineups_file` strict freshness + `player_lookup`, M12 v2 re-pin rejections, window-count gates, 19-module drift detection, and missing-panel `FileNotFoundError`).
- `ruff check`, `ruff format --check`, `mypy src/bil/models/apex scripts/apex_daily_run.py`, `bash -n scripts/apex_enroll_freeze.sh` -> clean.
- `pulse-freeze-v2.json` -> `72/72` matched; zero M12 v2 frozen files modified.
- `scripts/apex_enroll_freeze.sh --dry-run` -> FreeTSA-signed & verified offline (`pinned_modules_verified: 19`, `window_games: 725`, `window_weeks: 15`).
- Independent Opus 5.6 review (`b2cc4bf9-0b49-4497-b0a2-bdf54ee700d0`): `APPROVE` at `619d3a63`, approving the 1-string M12 Totals path fix (`src/bil/evaluation/m12_totals.py, m12_totals_v2.py`) without further full re-review once CI passes; post-merge baseline RFC 3161 spec freeze (`spec_frozen_awaiting_eve_repin`) follows immediately on clean merged `main`.
