# December 27, 2026 · M16 NBA.com Enrichment Capture & APEX Next-Generation Model

**Complete (research package + locked 2024–26 evaluation).**
Branches / PRs: `feat/m16-nba-enrich` -> PR #994 (merged `803f9c65`); `feat/m16-apex-model` -> PR #995 (core library frozen at `a6063061`) · [Research report](../research/apex-m16.md) · [Results JSON](../research/apex-m16-results.json) · [ADR-0142](../DECISIONS.md#adr-0142--apex-daily-multi-source-model-package-and-202426-locked-evaluation-m16)

## Objective and work done

1. **Part A — NBA.com enrichment capture (merged in PR #994, `803f9c65`):**
   - Politely captured all 692/692 enrichment responses (`playerindex`, `drafthistory`, `draftcombinestats`, `leaguedashptdefend`, `leaguedashplayershotlocations`, `leaguedashteamshotlocations`, `leaguedashplayerclutch`, `leaguedashptstats`) via `Foundation.URLSession` at 2.0 s spacing (`season_end <= 2026`, zero `2026-27` rows) plus 209/209 Playoffs `leaguedashplayerptshot` splits (`2015-16`–`2025-26`).
   - Remediated both Opus 5.6 blockers (`to_year` dropped from `player_index`, strict `season_end <= 2026` parser/build enforcement, exact pooled `pt_defend.freq`) into `data/processed/nba-enrich-v2/` and `data/processed/synergy-ptshot-673/v2/`.

2. **Part B — APEX next-generation basketball model with Astra 6.3 (`feat/m16-apex-model`, PR #995):**
   - Completed Phase 1 forensics, Phase 2 multi-track DEV runs (`<= 2023-24`, `7,057` RS games), and Phase 2.5 partner critique with Astra 6.3 (`codex/gpt-6.3-astra`).
   - Resolved all five Astra P0 pre-freeze blockers and froze the core library `src/bil/models/apex/` + `tests/test_apex.py` at `a6063061` prior to running Stage 3 (the H2 design-matrix priors, H4 ridge penalties, and Track B LightGBM settings live in the five untracked external-disk Stage 3 scripts matching pre-freeze DEV, while `stage33`'s H4 online recursions were re-implemented after `a6063061` with different constants before scoring so H4/combined Totals are not pre-registered; all five script SHA-256 hashes are recorded in `docs/research/apex-m16.md`).
   - Executed Stage 3.1 (Gold FT-aware panels + 100% `nba-enrich-v2` + Track B walk-forward minutes), Stage 3.2 (30 Gold seasons `1996-97`–`2025-26` APEX Daily Kalman, `1,400,343` daily snapshots), Stage 3.3 (market-free forecasts, `< 1.5e-13` exact closing attribution ledger across `14,128` games, and 80-season `1946–2026` historical player-impact bridge with `37,476` player-seasons), and Stage 3.4 (one-shot isolated `2024-25` & `2025-26` market evaluation).

## Key results (one-shot `2024–26`, zero `2026-27` data rows, `retrospective_exposed`)

- **Exposure disclosure:** Both arms inherit upstream exposure (`jalen_v2.signals` and 51 `role_982` features developed/evaluated through `2024-25`–`2026-27`, excluding standalone post-hoc `#974` citing a `2026-27` reversal while H2 retains six regularized `#974`-style pressure terms, plus Arm 2 `JALEN v2` `2024-25` design & `2025-26` prior opening). Zero `2026-27` rows entered the pipeline, but `2026-27` repo findings through Dec 23 influenced design choices.
- **Pooled RS (`2024–26`, `n = 2,450`, T-30 official injury PDFs with 4 matched RS fallback games):**
  - `APEX Ensemble 50/50 [T-30]`: `13.62189` RMSE (`−0.09500 [−0.1823, −0.0102]` vs. Vegas Close `13.71689`; `−0.06957 [−0.1139, −0.0232]` vs. JALEN v1 `13.69146`; `−0.05800 [−0.0908, −0.0249]` vs. JALEN v2 `13.67989`), Win LL `0.57126` (`−0.00217 [−0.00380, −0.00049]` vs. JALEN v2, `−0.00452` vs. Close), `53.70%` ATS all (95% CI ~`51.4–56.0%`) / `56.70%` ≥2 / `58.04%` ≥3.
  - `APEX Standalone H2 [T-30]`: `13.61628` RMSE (`−0.10062 [−0.1939, −0.0096]` vs. Vegas Close; `−0.07519 [−0.1454, −0.0016]` vs. JALEN v1), `54.15%` ATS all / `56.79%` ≥2. Gains were concentrated in `2024-25`; in `2025-26` alone, H2 vs. v1 was `−0.002 [−0.120, +0.117]` and no T-30 RMSE/LL CI excluded zero.
- **Playoffs (`2024–26`, `n = 169` / 30 series):** `APEX H2 [T-30]` `16.18449` vs. Vegas Close `15.87546` (`+0.30903 [−0.1542, +0.8135]`) — did not beat Close; `11` of `169` games (`5` `2026` Finals games with null team IDs + `6` `2024-25` Playoff games absent from `stats-mirror-936-v3/game.parquet`) fell back to injury-free `rotation_2026`.
- **Totals (`2024–26`):** RS `18.2933` vs. Close `17.9735` (`+0.3197`); Playoffs `19.0791` vs. Close `17.5811`. Omitting the `rotation_2026` fallback in `stage33`'s `H4` helper left all `17` missing-minutes games (`11` PO + `6` RS) zero-filled and contaminated subsequent weekly refits (non-locked reviewer diagnostic with fallback restored: `18.2793` RS, `17.4937` PO). Locked figures kept verbatim.
- **Exact attribution & zero-leakage audits:** Holdout max ledger error `1.07e-14` margin / `1.14e-13` total across `2,629` RS+PO games; all 13 Phase 3 parquet artifacts stop at `max_season_end = 2026`; every selected `2024–26` injury report was an `official_pdf` published `<= tip_utc - 30 min`. Small `skeleton_2026` debut/450-day-gap same-day inclusion (`+0.00023` Ensemble sensitivity) disclosed in `apex-m16.md`.

## Verification

- `PYTHONPATH=src .venv/bin/pytest -q tests/test_apex.py tests/test_market_eval_lineage.py` -> `7 passed`
- `ruff check src/bil/models/apex tests/test_apex.py` & `ruff format --check` -> clean
- `mypy src/bil/models/apex` -> `Success: no issues found in 5 source files`
- `PULSE` `pulse-freeze-v2.json` all 72 `code_sha256` entries verified `0` mismatches.
- PR #995 CI: 5/5 green on `2ef39a73` (final documentation-only commit requires green CI prior to merge).
- Independent adversarial review by Opus 5.6 (`77f62d52-c75c-4185-8972-878747723c24`): verified all metrics, hashes, `0.0` H2/H4 reproduction, `< 1.5e-13` ledger closure, and governance; flagged documentation-accuracy blockers across two rounds, all remediated without altering frozen code or locked numbers.

## Remaining risks & next actions

- Fix `minutes_v2` game-schedule ingestion (covering both the 11 null-team-ID Cup/Finals games and the 6 absent `2024-25` Playoff games in `stats-mirror-936-v3/game.parquet`), restore the `rotation_2026` fallback and pre-register H4's online recursions, remove the debut `logs` union in `skeleton_2026`, and add internal `MAX_SEASON_END` guards + unit tests in `head.py`/`ratings.py` before any future run.
- Live deployment or prospective `2026-27` evaluation remains unauthorized and must use a fresh freeze strictly over games played after that freeze.
- External-disk pipeline scripts and artifacts live under `/Volumes/Mini SSD/bil-nextgen-out/phase3/`.
