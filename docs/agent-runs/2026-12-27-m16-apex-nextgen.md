# December 27, 2026 · M16 NBA.com Enrichment Capture & APEX Next-Generation Model

**Complete (research package + locked 2024–26 evaluation).**
Branches / PRs: `feat/m16-nba-enrich` -> PR #994 (merged `803f9c65`); `feat/m16-apex-model` (pre-registration freeze `a6063061`) · [Research report](../research/apex-m16.md) · [Results JSON](../research/apex-m16-results.json) · [ADR-0142](../DECISIONS.md#adr-0142--apex-daily-multi-source-model-package-and-202426-locked-evaluation-m16)

## Objective and work done

1. **Part A — NBA.com enrichment capture (merged in PR #994, `803f9c65`):**
   - Politely captured all 692/692 enrichment responses (`playerindex`, `drafthistory`, `draftcombinestats`, `leaguedashptdefend`, `leaguedashplayershotlocations`, `leaguedashteamshotlocations`, `leaguedashplayerclutch`, `leaguedashptstats`) via `Foundation.URLSession` at 2.0 s spacing (`season_end <= 2026`, zero `2026-27`) plus 209/209 Playoffs `leaguedashplayerptshot` splits (`2015-16`–`2025-26`).
   - Remediated both Opus 5.6 blockers (`to_year` dropped from `player_index`, strict `season_end <= 2026` parser/build enforcement, exact pooled `pt_defend.freq`) into `data/processed/nba-enrich-v2/` and `data/processed/synergy-ptshot-673/v2/`.

2. **Part B — APEX next-generation basketball model with Astra 6.3 (`feat/m16-apex-model`):**
   - Completed Phase 1 forensics, Phase 2 multi-track DEV exploration (`<= 2023-24`, `7,057` RS games), and Phase 2.5 partner critique with Astra 6.3 (`codex/gpt-6.3-astra`).
   - Resolved all five Astra P0 pre-freeze blockers and froze `src/bil/models/apex/` + `tests/test_apex.py` at `a6063061` before evaluating `2024-25` and `2025-26`.
   - Executed Stage 3.1 (Gold FT-aware panels + 100% `nba-enrich-v2` + Track B walk-forward minutes), Stage 3.2 (30 Gold seasons `1996-97`–`2025-26` APEX Daily Kalman, `1,400,343` daily snapshots), Stage 3.3 (market-free forecasts, `< 1.5e-13` exact closing attribution ledger across `14,128` games, and 80-season `1946–2026` historical player-impact bridge with `37,476` player-seasons), and Stage 3.4 (one-shot isolated `2024-25` & `2025-26` market evaluation).

## Key results (one-shot locked `2024–26`, zero `2026-27`, `retrospective_exposed`)

- **Pooled RS (`2024–26`, `n = 2,450`, strict pregame T-30):**
  - `APEX Ensemble 50/50 [T-30]`: `13.62189` RMSE (`−0.09500 [−0.1823, −0.0102]` vs. Vegas Close `13.71689`; `−0.06957 [−0.1139, −0.0232]` vs. JALEN v1 `13.69146`; `−0.05800 [−0.0908, −0.0249]` vs. JALEN v2 `13.67989`), Win LL `0.57126` (`−0.00217 [−0.00380, −0.00049]` vs. JALEN v2, `−0.00452` vs. Close), `53.70%` ATS all / `56.70%` ≥2 / `58.04%` ≥3.
  - `APEX Standalone H2 [T-30]` (zero JALEN v2 `2024-25` design exposure): `13.61628` RMSE (`−0.10062 [−0.1939, −0.0096]` vs. Vegas Close; `−0.07519 [−0.1454, −0.0016]` vs. JALEN v1), `54.15%` ATS all / `56.79%` ≥2.
- **Playoffs (`2024–26`, `n = 169` / 30 series):** `APEX H2 [T-30]` `16.18449` vs. Vegas Close `15.87546` (`+0.30903 [−0.1542, +0.8135]`) — did not beat Close.
- **Totals (`2024–26`):** RS `18.2933` vs. Close `17.9735` (`+0.3197`); Playoffs `19.0791` vs. Close `17.5811` (distorted by one unpatched fallback bug on `0042400121` in `stage33`'s `H4` helper, documented candidly without retroactively altering locked numbers).
- **Exact attribution & zero-leakage audits:** Holdout max ledger error `1.07e-14` margin / `1.14e-13` total across `2,629` RS+PO games; all 13 Phase 3 parquet artifacts audited `max_season_end = 2026`; T-30 injury inputs audited 100.0% `official_pdf` (`2024-25`) and 99.96% `official_pdf` (`2025-26`) with `published_at <= tip_utc - 30 min`.

## Verification

- `PYTHONPATH=src .venv/bin/pytest -q tests/test_apex.py tests/test_market_eval_lineage.py`
- `ruff check src/bil/models/apex tests/test_apex.py` & `ruff format --check src/bil/models/apex tests/test_apex.py`
- `mypy src/bil/models/apex`
- `PULSE` `pulse-freeze-v2.json` pinned files verified untouched (`0` mismatches).
- Independent adversarial review by Opus 5.6 (`claude/claude-opus-5-6`) before merge.

## Remaining risks & next actions

- `stage33` `build_h4_totals_2026()` needs the `rotation_2026` fallback that `H2` already uses before any future Totals run.
- Live deployment or any `2026-27` prospective evaluation remains unauthorized; `2026-27` stays strictly untouched for a clean prospective test if later approved.
- External-disk artifacts live under `/Volumes/Mini SSD/bil-nextgen-out/phase3/`.
