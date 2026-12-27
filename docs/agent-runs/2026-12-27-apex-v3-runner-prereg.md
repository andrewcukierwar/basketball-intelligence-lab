# December 27, 2026 · APEX v3 (`apex-m16-v3`) Tracked Runner, Live T-0 Tipoff, Issue #996 Closure & 2027 Pre-Registration

**Complete (pending review & CI).** Branch `feat/apex-v3-runner-tipoff-prereg` ·
[Issue #996](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/996) ·
[APEX v3 report](../research/apex-m16-v3-runner-and-prereg.md) ·
[ADR-0144](../DECISIONS.md#adr-0144--apex-m16-v3-tracked-runner-live-t-0-tipoff-rescoring-issue-996-closure-and-2027-prospective-pre-registration)

## Work done

1. **Completed remaining Issue #996 items (`Closes #996`):**
   - Restored `head_coach_id` from `game-context-v4-coach-two-column-r3` + causal forward-carry (`100%` `2016–27` coverage), tightened `totals.py` coach guard to `>= 90%`, and removed silent `pl_od`/`tm_od` fills in `runner.py`.
   - Calibrated H4 Totals `env_halflife_games = 30.0` strictly on DEV (`2019–24` U-curve optimum: `18.5319` H4 / `18.4873` combined), improving `2024–26` RS Totals (`18.1897`) and `2026–27` RS Totals (`17.9597`, `−0.0425` vs. `v2`, bias halved `+1.25 -> +0.65`).
   - Built strictly causal Playoff 3-year PBP Ridge RAPM (`playoffs.py`, `lam=3500`, `po_wt=2.0`, 75/25 blend): improved DEV Playoffs `2019–24` by `−0.0273` (`13.9010` vs. Close `13.9592`), trailed H2 by `+0.0565` on `2024–26` Playoffs (`16.2117` vs. `16.1552`) — kept `APEX H2` primary for Playoffs and retained `playoffs.py` as a tracked diagnostic.
2. **Tracked runner, live T-0 confirmed lineups & 2027 prospective pre-registration:**
   - Added `src/bil/models/apex/{playoffs,tipoff,runner,preregistration}.py`, `scripts/apex_daily_run.py`, and `scripts/apex_enroll_freeze.sh`.
   - Verified `apex_daily_run.py tipoff-replay` end-to-end across all `14,593` games (`1.42e-14` margin / `1.42e-13` total closure) and `8/8` live `2026-12-26` confirmed-lineup receipts with causally trained `Fives` (`12.14` min mean L1 shift, `1.78e-15` max T-0 closure, `2.44e-15` T-30 parity).
   - Verified `scripts/apex_enroll_freeze.sh --dry-run` with real FreeTSA RFC 3161 signing and offline verification (`725` games, `15` weeks, `10` pinned modules).

## Verification

- `PYTHONPATH=src pytest -q tests/test_apex.py tests/test_market_eval_lineage.py` -> `14 passed`
- `ruff check`, `ruff format --check`, `mypy src/bil/models/apex scripts/apex_daily_run.py`, `bash -n scripts/apex_enroll_freeze.sh` -> clean
- `pulse-freeze-v2.json` -> `72/72` matched
- Independent Opus 5.6 adversarial review + 5/5 green CI required prior to merge; post-merge RFC 3161 baseline prospective freeze on merged `main` commit immediately afterward.
