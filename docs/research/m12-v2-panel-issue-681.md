# M12 v2 full-history possession panel (#681, parent #666 core spec §§1–2)

**Status:** implemented and real-run verified 2026-12-15 (Experimental claims are
from the runs in "Real-run evidence" below; **Documented** = code/design pin in
the repo; **Original** = this issue's loader/cache design).

## Summary

`src/bil/models/m12_v2_panel.py` loads possessions for any subset of seasons
2002–2025 (start-year keys) as a `PanelV2`: the v1 `PossessionPanel` built by the
frozen v1 `build_panel` (so v1 helpers such as `_subdesign` /
`build_fractional_design` work unchanged — verified) plus 1:1-aligned
`possession_seq`, `stream_revision`, `game_id`, per-possession `stratum_code`,
the canonical 8-column pre-possession `context` matrix with `neutral_unknown`,
and the #547 `ft3p` luck-adjusted training target `y_luck_pp100` (training only;
scoring stays on raw `base.y_pp100`). No existing file under `src/` was modified.

| Start year | Source (Documented) | Split root | Stratum |
|---|---|---|---|
| 2023, 2024 | `season_sources()` gold pins | `stint-split-v1-reviewed` | `gold` |
| 2025 | `season_sources()` silver pin | `stint-split-v1-reviewed` | `silver` |
| 2004–2010, 2012, 2014–2016, 2018–2022 | `season_sources()` | `stint-split-v1-reviewed` | `canonical_history` |
| 2002, 2003, 2011, 2013 | `regular_season_sources()` | `stint-split-v1-issue490` (regular only) | `continuous_490` |
| 2017 | new v3v2 source (below) | `stint-split-v2-issue666` (regular only) | `training_only_partial_season` |

Bronze 1996–2001 sources are registered with their scout-verified pins
(`BRONZE_PINS`, stratum `bronze_historical`, split root
`stint-split-v2-issue666-bronze`) so the loader accepts those seasons once
ledgers are emitted; they are out of primary scope and were not emitted here
(documented follow-up, core spec §1).

## 2017–18 emission and bias check

`scripts/m12_v2_emit_2017.py` emits split ledgers with
`stint_split.build_season` from the `issue-490-v3v2-fouls-v1` pilot (not v3r4,
whose archives lack `shotValue` — S01), regular season only, cohort
`training_only_partial_season`, exclusive-create into
`data/processed/stint-split-v2-issue666/2017-18/`. It was run for real against
the main checkout's `data/`. The emitted `manifest.json` records pilot SHA-256
`2cab6c95…737d8`, row SHA-256 `1fa6ee47…26a9`, and output SHA-256s
`possession_segment 0c5436d8…5c`, `stint_ledger 8b90141b…d6b69`,
`attempt_ledger b0da9cdd…725e50`, `score_ledger 25480239…1a101b` (full values in
the manifest on disk). Counts: 251,374 segments / 51,692 stints / 227,223
attempts / 118,632 score rows; the panel loads exactly **204,330 regular
possessions** (178,020 stable), matching the pre-registered expectation.

Bias check (quarantined = pilot `game_review.accepted=false`, regular games;
box scores are the SHA-pinned `BOX_PINS[2017]` team logs, verified on read;
full JSON at `/Volumes/Mini SSD/bil-m12v2-out/issue681/bias-2017.json`):

- 1,054 accepted vs 176 quarantined of 1,230 regular games; reasons:
  parser_error 100, unsupported_reorder 68, player_plus_minus_mismatch 4,
  v3_box_final_mismatch 2, unresolved_starters 1, v3_period_score_mismatch 1.
- No detected difference in home margin (−0.13 pts, Welch p=0.91), |margin|
  (+0.23, p=0.74), total points (−1.37, p=0.42), or home win rate (57.4% vs
  58.0%, χ² p=0.88); box pace estimate is +0.79 possessions/48 higher in
  quarantined games (Welch p=0.056, Mann–Whitney p=0.11; Holm-adjusted p=0.28
  over the five primary tests) — not significant after adjustment.
- **Month is strongly associated** (χ² p≈2.5e-63): quarantine rates are 55% in
  October (57/104) and 37% in November (79/213) versus ≤5% in Dec–Apr.
  Home-team association is not significant overall (χ² p=0.11; per-home-team
  rates 2–29%). Interpretation: 2017 is safe as a training-only stratum for
  margin/pace-conditional estimation, but early-season 2017 possessions are
  underrepresented; downstream folds must keep the `training_only_partial_season`
  label and never evaluate on 2017 (core spec §1).

## Panel construction (Original design, Documented inputs)

- Base possessions, segments, raw targets: frozen
  `m12_luck._load_season(..., ft_evidence=None)` per season (single-pass: panel
  arrays, luck targets, and keys all come from the same `SeasonData`), then v1
  `build_panel`. Attempts are discarded per season after pool extraction, so
  peak memory stays at single-season scale (~1.0–1.3 GiB, below).
- Context (additive query, same pins): split-manifest/output hashes are
  re-verified, then `canonical_views` registers the pinned pilot tables.
  Score/clock are the event cumulative strictly before the possession's first
  segment `start_seq` (ASOF; no-prior possessions get 0–0 and a clock clamped
  to the period start, exactly the #223/#607/xPM rule); home/away/neutral come
  from the official game revision via `game_stream`. Columns are the canonical
  8 (`CONTEXT_COLUMNS`): offense margin before the possession clipped to
  [−20, 20], period dummies, `end_of_period` (≤24 s left), `final_two_minutes`
  (period ≥4, ≤120 s left), `offense_home` +1/−1 and 0 only if the site is
  known neutral. `neutral_unknown` flags `neutral_site IS NULL` — in the real
  run that is **all 5,692,115 possessions** (no flagged-neutral rows), so the
  ±1 coding is the designated-home coding and no neutral stratum is claimable.
  Context rows are re-aligned to panel order by the full
  (game, stream, possession_seq) key and fail closed on any missing, extra, or
  duplicate key or on segment period/offense disagreement.
- Luck targets: frozen `_season_targets` (`ft3p`), chained chronologically with
  `prior_pools` / stable-prior pools and `check_season_boundary` enforced.
  2002 is the seed season with empty prior pools (the "2002 or 2003 prior-only
  seed" of the spec, read as: the first primary season supplies pools for its
  successor); any later subset first loads its immediately preceding season
  prior-only, so hats are strictly-earlier regardless of subset. The loader
  asserts `targets["raw"]` equals the segment control points exactly.
  `y_luck_pp100 = ft3p × 100`; scoring code must keep using raw `y_pp100`
  (#547 trap, S08).
- Caches: `write_panel_caches` streams one season at a time to
  `/Volumes/Mini SSD/bil-m12v2-out/panel-cache/<label>.npz` (exclusive-create)
  with `manifest.json` holding each file's SHA-256 plus its pinned inputs
  (pilot/row builds and manifest hashes, split root, split-manifest SHA).
  `load_panel_v2_from_cache(cache_dir, seasons)` verifies hashes fail-closed,
  checks cached year/label/counts/luck flags against the manifest, and rebuilds
  via v1 `build_panel` over the requested subset's player union.
  `save_panel_v2_cache` provides the same format from an in-memory panel.
- `compare_context_to_xpm` fails closed on any of the 8 columns mismatching
  `xpm-possessions-v3` over the key-triple overlap.

## Real-run evidence (Experimental)

Outputs (SSD, outside the repo): caches + manifest in
`/Volumes/Mini SSD/bil-m12v2-out/panel-cache/` (manifest SHA-256
`c7197ed7660fbeeb8342d150ad8531243f09afda8f7c4ddf0e5387dabeb634e6`, 2.0 GB of
npz), per-season evidence JSON at
`/Volumes/Mini SSD/bil-m12v2-out/issue681/evidence.json`, bias JSON beside it.
Runner: `/Volumes/Mini SSD/bil-m12v2-out/issue681/run_evidence.py` (held a heavy
slot, 2 threads). Cache write for 2002–2025 took 111 s at 1,705 MiB peak RSS.
Reconstructing all 24 seasons from cache took 5.4 s at 3,282 MiB peak:
5,692,115 possessions (5,398,544 regular, 4,947,078 stable), 6,969,935
segments, 2,453 players. Direct-vs-cache arrays for 2021–22 are bit-identical
(y, luck, context, keys, segments). Context vs `xpm-possessions-v3`: **0
mismatched cells over 4,038,031 overlapping possessions across all 19 seasons
with xpm files** (2002, 2003, 2011, 2013, 2017 have no xpm file; overlap 0 by
construction there). Luck drift (luck − raw, pp100) ranges −0.17…+0.10 by
season. Per-season timed loads below are single-season subprocesses including
the prior-season prior-only load needed for luck hats (RSS = subprocess peak,
MiB, darwin bytes).

| Season | Stratum | Poss. | Regular | Stable | Ctx cov. | Neutral unk. | No-prior | Luck adj. poss. | Luck drift pp100 | Load s | RSS MiB | xpm overlap | xpm mism. |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2002-03 | continuous_490 | 215724 | 215724 | 188234 | 1.00 | 215724 | 1172 | 61294 | -0.1347 | 3.92 | 1020 | 0 | 0 |
| 2003-04 | continuous_490 | 213025 | 213025 | 185418 | 1.00 | 213025 | 1169 | 61501 | -0.1698 | 5.70 | 1087 | 0 | 0 |
| 2004-05 | canonical_history | 236100 | 221348 | 203465 | 1.00 | 236100 | 1286 | 72455 | -0.0526 | 6.06 | 1187 | 203465 | 0 |
| 2005-06 | canonical_history | 238914 | 223033 | 205754 | 1.00 | 238914 | 1308 | 74787 | -0.0453 | 6.49 | 1217 | 205754 | 0 |
| 2006-07 | canonical_history | 237965 | 223928 | 204981 | 1.00 | 237965 | 1287 | 75443 | -0.0784 | 6.72 | 1225 | 204981 | 0 |
| 2007-08 | canonical_history | 240991 | 225738 | 209831 | 1.00 | 240991 | 1300 | 77382 | +0.0993 | 6.86 | 1204 | 209831 | 0 |
| 2008-09 | canonical_history | 240599 | 225362 | 209819 | 1.00 | 240599 | 1304 | 77830 | -0.0273 | 6.77 | 1228 | 209819 | 0 |
| 2009-10 | canonical_history | 242075 | 227352 | 211229 | 1.00 | 242075 | 1302 | 77680 | -0.0113 | 6.96 | 1231 | 211229 | 0 |
| 2010-11 | canonical_history | 239514 | 225178 | 208010 | 1.00 | 239514 | 1296 | 76240 | +0.0503 | 7.06 | 1222 | 208010 | 0 |
| 2011-12 | continuous_490 | 179997 | 179997 | 156703 | 1.00 | 179997 | 979 | 56337 | -0.1700 | 5.66 | 1089 | 0 | 0 |
| 2012-13 | canonical_history | 237760 | 222348 | 206729 | 1.00 | 237760 | 1285 | 77594 | +0.0876 | 5.86 | 1199 | 206729 | 0 |
| 2013-14 | continuous_490 | 230302 | 230302 | 200672 | 1.00 | 230302 | 1218 | 78697 | +0.0233 | 6.25 | 1179 | 0 | 0 |
| 2014-15 | canonical_history | 244903 | 229660 | 211890 | 1.00 | 244903 | 1296 | 85311 | +0.0515 | 6.74 | 1164 | 211890 | 0 |
| 2015-16 | canonical_history | 248198 | 232336 | 215087 | 1.00 | 248198 | 1292 | 89632 | -0.0389 | 6.67 | 1250 | 215087 | 0 |
| 2016-17 | canonical_history | 248370 | 233493 | 215884 | 1.00 | 248370 | 1287 | 96313 | -0.0823 | 6.73 | 1265 | 215884 | 0 |
| 2017-18 | training_only_partial_season | 204330 | 204330 | 178020 | 1.00 | 204330 | 1053 | 80912 | -0.0004 | 5.78 | 1139 | 0 | 0 |
| 2018-19 | canonical_history | 256845 | 241195 | 223686 | 1.00 | 256845 | 1286 | 107976 | +0.0615 | 6.27 | 1272 | 223686 | 0 |
| 2019-20 | canonical_history | 225227 | 209182 | 195128 | 1.00 | 225227 | 1123 | 99030 | -0.1283 | 6.24 | 1169 | 195128 | 0 |
| 2020-21 | canonical_history | 229190 | 212852 | 200256 | 1.00 | 229190 | 1157 | 101425 | +0.0830 | 6.01 | 1167 | 200256 | 0 |
| 2021-22 | canonical_history | 256017 | 239501 | 223043 | 1.00 | 256017 | 1306 | 115246 | -0.1032 | 6.51 | 1290 | 223043 | 0 |
| 2022-23 | canonical_history | 256456 | 240280 | 224039 | 1.00 | 256456 | 1292 | 114132 | +0.0734 | 6.75 | 1298 | 224039 | 0 |
| 2023-24 | gold | 255337 | 240310 | 223264 | 1.00 | 255337 | 1299 | 114058 | +0.0473 | 6.73 | 1290 | 223264 | 0 |
| 2024-25 | gold | 254727 | 238656 | 221940 | 1.00 | 254727 | 1289 | 118264 | +0.0275 | 6.72 | 1288 | 221940 | 0 |
| 2025-26 | silver | 259549 | 243414 | 223996 | 1.00 | 259549 | 1305 | 120368 | +0.0629 | 6.85 | 1324 | 223996 | 0 |

## Verification

- `pytest -q tests/test_m12_v2_panel.py` — 8 passed (synthetic, data-free).
- Full suite `pytest -q -p no:cacheprovider` — 3134 passed, 6 skipped.
- `ruff check .` clean; `ruff format --check .` clean (1245 files);
  `mypy src` clean (319 files).
- No existing `src/` file modified (additive module + tests + one script).

## Deviations and open risks

- 2002 seed read as empty prior pools (see above); downstream reviewers should
  confirm this matches the intended "2002 or 2003 as prior-only seed" for
  2004-target folds (there, 2003 is loaded prior-only exactly as #547 did).
- xpm validation is a provided fail-closed function exercised in the real run,
  not an automatic step inside `load_panel_v2` (which instead fail-closed
  aligns context keys to panel possessions); seasons without xpm files are
  covered by the alignment assert only.
- All possessions are `neutral_unknown` (official site NULL everywhere):
  `offense_home` is designated-home coding; any neutral-site sensitivity must
  use the flagged games from #223's audit, not this panel.
- 2017 quarantine is month-concentrated (Oct/Nov); keep the stratum label,
  never evaluate on 2017, and consider month sensitivity in prior fits.
- Bronze 1996–2001 registration pins are scout-verified manifest hashes;
  emission/load-back of 1997–2001 was inferred, not run (only 1996 in S01).
- The emission script was `ruff format`-formatted after the real emission run;
  formatting changed whitespace only (destination now exists, so the run itself
  is exclusive-create protected and was not repeated).
