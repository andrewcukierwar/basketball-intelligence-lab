# Agent Run Handoff — Issues #491 & #492 (Bronze historical PBP 1996–2002; Era-1 pre-1996 boxes + 3-era contract)

- **Branch/worktree:** `codex/hist-491-492` in `/Volumes/Mini SSD/code/bil-491-492` (separate worktree off `origin/main` `f5b7e6a`; `data/` symlinked to the main checkout's private gitignored data). 15 subagent waves used: 12 research agents (pins, sources, rights, columns, gates, IDs, bridge inventory), then targeted test/review/compute agents.
- **Objective:** #491 bronze-tier backfill 1996–97…2001–02; #492 pre-1996 (1946–96) box source + 3-era tiered impact contract. Acceptance checked against issue texts + falsification clauses.

## Work done

**#491**
- Pins for 1996–2000 in `pilot_sources.py` (Shufinskiy @`46488f0f`, Bill Mill ending 1997–2001, Bentes lineup ending 1997–2001; pbpstats evidence from 2000 only) with measured #51 register rows; `test_pilot.py` updated.
- `bil.data.historical_tier` (ADR-0068): bronze years 1996–2002, 85% per-type floor, 0.5% unresolved, `invariants_failed==0` required, receipt-side labeling via `season_quality --bronze`; gold outputs unchanged with flag off; disjoint from gold `SEASON_PINS`.
- Parser v7→v9 recovery for 1996–97 file format (jump-ball-first periods, duplicate period starts, V3 order intersect), labeled per game. Independent review (first shim) caught patch-expiry/later-period gaps; fixed and regression-tested.
- Full builds `issue-491-two-rules-v4` (parser v9, both reviewed rules): coverage 89.9–100% per type; bronze sweep (7 seasons incl. pre-existing 2001–02/2002–03) = all `bronze_eligible`, gold `fails_hard_limit` disclosed; unresolved 0.039–0.198%. `pilot check` 26/26 all seasons. Shotdetail join ~100% in accepted games. Box coverage exact (29 teams; 1,189-game schedules, 725 lockout). Bentes time-share 1.0 all seasons; starters 51/54 agree. Canonical rows built (179,580 / 184,788 / 115,577 / 198,776 / 193,583 / 193,922 model rows 1996–2002). Report: `docs/research/historical-backfill-1996-2002.md`.

**#492**
- Audit `docs/research/pre-1996-box-source-audit.md`: only SportsDataverse mirrors reach pre-1996 for free (1993–94+); both pinned/ingested (`bil.data.historical_box`, native + ESPN canonical outputs, defects measured: ESPN missing 5 games ×2 seasons, Martin null-minutes 1994–95, team_box_1996 VAN missing, placeholder ±). 1946–93 bounded to the maintainer-run official-NBA `LeagueGameLog` route — `scripts/capture_era1_nba_stats.py` authored with era null-map, refuses non-maintainer runs; agent probes timed out (no data). Kaggle fallbacks recorded (maintainer account only); BRef-derived excluded. ABA out of scope (separate league/source decision).
- Contract `docs/research/tiered-historical-impact-contract.md` + ADR-0069: era heads, availability-mask router (never coalesce-to-zero), possession-weighted centering (ADR-0058 scoped), DARKO-form uncertainty, identity gates.
- Bridge W1 executed (`bridge-validation-v1.json`): BPM `lead_off` vs LEBRON RAPM 2004–13 — offense/total pass; **defense SD ratio 0.550 fails** → contract requires recalibration-or-within-era-only for Era-1 defense.

## Key decisions / tradeoffs

- Bronze floors 85% / 0.5% (single-point constants in `historical_tier.py`): every season passes with margin except none is close on coverage; unresolved is the binding disclosed tolerance.
- Parser recovery over box-only fallback for 1996–97: falsification threshold (<75%) was triggered pre-fix (72.9% regular) solely by a file-format/parser incompatibility; after disclosed v8/v9 rules the season reaches 89.9%/94.4% with all hard checks intact, and invariance vs v8 proved no previously accepted rows change.
- #492 closed via its falsification clause for 1946–93 (bounded + exact route recorded) rather than claiming a full archive; maintainer pilot is a follow-up issue.

## Verification (real results)

- Targeted suites pass (tier 10, historical_box 22, capture_era1 5, pilot 46, season_quality 11, rapm_rows/conditional/m11/epm-freeze updates). Full CI-equivalent run on the final tree: `ruff check .` clean, `ruff format --check .` clean (875 files), `mypy src` clean (234 files), `pytest -q` **1604 passed, 21 skipped** (merged CI; corrected post-merge by #508 - the ruff/mypy file counts on this line are branch-time).
- Pilot `check` 26/26 ×5 seasons; season-quality bronze sweep 7/7 eligible with `invariants_failed=0`.
- Parser invariance (v8→v9): 0 accepted games lost, common-game rows identical in 5 tables ×5 seasons.
- Independent reviews: parser shim review (2 blockers found & fixed pre-merge); cumulative parser review (no blockers; v6-vs-v9 zero row diffs on 924 common games, empirically verified); bronze integration review (claims verified incl. byte-identical gold A/B; low hardening applied); historical_box review (medium findings on crosswalk labeling/1-to-1, native-path brittleness, atomicity, pin re-verification — all fixed); docs-vs-artifacts audit (every load-bearing number verified; 5 wording fixes applied). EPM freeze rebound as v3 (ADR-0070) because `pilot_sources.py` is freeze-hashed.

## Blockers / next actions

1. Maintainer pilot capture for 1946–93 (follow-up issue with the 6-request protocol in the audit §2.1).
2. Era-1 ingest code gates to relax (30-team rosters, age floor, game-id parsing) once pilot data exists.
3. W1 bronze extension (pure-box ratings + RAPM fits on bronze rows) and W2 tracking-withholding computation per the contract §6.
4. Charlotte …2740/…2766 team-attribution decision recorded at Era-1 ingest time.

## References

PR: #503 (merged `dc338a5`). Issues: #491 (closed by PR), #492 (closed via falsification bound; maintainer-pilot follow-up filed). ADRs: 0068, 0069, 0070. Docs: historical-backfill-1996-2002, pre-1996-box-source-audit, tiered-historical-impact-contract, bridge-validation-v1.json.
