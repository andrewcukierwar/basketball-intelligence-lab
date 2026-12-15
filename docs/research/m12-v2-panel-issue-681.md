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
the canonical 8-column pre-possession `context` matrix with `neutral_unknown`
and the audit `offense_home_designated` coding, and the #547 `ft3p`
luck-adjusted training target `y_luck_pp100` (training only; scoring stays on
raw `base.y_pp100`). No existing file under `src/` was modified. Post-review
lead follow-up (neutral recode from the pinned game-context-v3 release,
`PanelV2` range validation, `luck_seed_empty` flag, v2 caches) is documented
inline below; the v2 cache-manifest SHA-256 downstream pin is
`7516c95e74bfca808e7a6642587995ce9efd328a52d726cda32da0f917b85943`.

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
  to the period start, exactly the #223/#607/xPM rule); designated home/away
  come from the official game revision via `game_stream`. Columns are the
  canonical 8 (`CONTEXT_COLUMNS`): offense margin before the possession
  clipped to [−20, 20], period dummies, `end_of_period` (≤24 s left),
  `final_two_minutes` (period ≥4, ≤120 s left), `offense_home` +1/−1 and 0
  only if the site is known neutral. Neutral identification (lead follow-up
  after round-1 review) uses the pinned `game-context-v3-release` ledger,
  verified exactly as the repo verifies it (manifest SHA-256
  `a60ea834…511b48b` equals `m12_environment.LEDGER_MANIFEST`;
  `game_context.parquet` hashes to the manifest's `output_sha256`
  `a64505b7…641f76423`): covered games get `offense_home=0` iff flagged
  neutral there and `neutral_unknown=False`; `neutral_unknown=True` only
  where the release lacks the game. The pilot `neutral_site` is NULL
  everywhere, so without this source every possession was coded ±1. The
  pre-recode designated coding is retained in `offense_home_designated`
  (±1 from the pilot official home, cross-checked fail-closed against the
  release's designated home — 0 disagreements). In the real run all 29,897
  panel games are release-covered (`neutral_unknown` = 0 possessions),
  205 panel games are neutral (of 214 in the release), recoding **41,052
  possessions** to `offense_home=0` (34,074 in 2019–20, mostly the bubble).
  Context rows are re-aligned to panel order by the full
  (game, stream, possession_seq) key and fail closed on any missing, extra, or
  duplicate key or on segment period/offense disagreement. `PanelV2`
  range-validates fail-closed: `offense_home_designated` ∈ {−1,1},
  `offense_home` ∈ {−1,0,1} and equal to designated or 0, `margin_clipped`
  ∈ [−20,20], dummy columns ∈ {0,1}, luck targets finite and ≥0 (1e-6
  tolerance).
- Luck targets: frozen `_season_targets` (`ft3p`), chained chronologically with
  `prior_pools` / stable-prior pools and `check_season_boundary` enforced.
  2002 is the seed season with empty prior pools (lead-confirmed reading of
  the "2002 or 2003 prior-only seed" spec line; audit flag `luck_seed_empty`
  is true only for 2002); any later subset first loads its immediately
  preceding season prior-only, so hats are strictly-earlier regardless of
  subset. The loader asserts `targets["raw"]` equals the segment control
  points exactly.
  `y_luck_pp100 = ft3p × 100`; scoring code must keep using raw `y_pp100`
  (#547 trap, S08).
- Caches: `write_panel_caches` streams one season at a time to
  `/Volumes/Mini SSD/bil-m12v2-out/panel-cache-v2/<label>.npz`
  (exclusive-create; format `m12-v2-panel-cache-v2`) with `manifest.json`
  holding each file's SHA-256 plus its pinned inputs (pilot/row builds and
  manifest hashes, split root, split-manifest SHA, game-context pins).
  `load_panel_v2_from_cache(cache_dir, seasons)` verifies hashes fail-closed,
  checks cached year/label/counts/luck flags against the manifest, rejects
  v1-format manifests (pre-recode), and rebuilds via v1 `build_panel` over
  the requested subset's player union. `save_panel_v2_cache` provides the
  same format from an in-memory panel. **Downstream pin:** the v2 cache
  manifest SHA-256 is
  `7516c95e74bfca808e7a6642587995ce9efd328a52d726cda32da0f917b85943` —
  consumers must pin it in their config (the loader verifies files against
  the manifest but does not authenticate the manifest itself). The v1 caches
  in `panel-cache/` (manifest
  `c7197ed7660fbeeb8342d150ad8531243f09afda8f7c4ddf0e5387dabeb634e6`) are
  superseded, left untouched, and rejected by the v2 loader.
- `compare_context_to_xpm` fails closed on any of the 8 columns mismatching
  `xpm-possessions-v3` over the key-triple overlap. Internally it compares
  column 0 from `offense_home_designated` (xpm's coding) and reports
  `neutral_recode_overlap` in its audit (round-2 blocker fix: previously the
  substitution was done by callers externally).

## Real-run evidence (Experimental)

Outputs (SSD, outside the repo): v2 caches + manifest in
`/Volumes/Mini SSD/bil-m12v2-out/panel-cache-v2/` (manifest SHA-256
`7516c95e74bfca808e7a6642587995ce9efd328a52d726cda32da0f917b85943`, 1.9 GB of
npz — the downstream pin above), per-season evidence JSON at
`/Volumes/Mini SSD/bil-m12v2-out/issue681/evidence-v2.json`, bias JSON beside
it, v1 evidence retained as `evidence.json`. Runner:
`/Volumes/Mini SSD/bil-m12v2-out/issue681/run_evidence_v2.py` (held a heavy
slot, 2 threads; verified the v1 manifest SHA unchanged before/after).
Cache write for 2002–2025 took 113 s at 1,741 MiB peak RSS. Reconstructing all
24 seasons from cache took 6.0 s at 2,890 MiB peak: 5,692,115 possessions
(5,398,544 regular, 4,947,078 stable), 6,969,935 segments, 2,453 players,
41,052 neutral-recoded possessions, 0 neutral-unknown, luck min 0.0.
Direct-vs-cache arrays for 2021–22 were bit-identical in the v1 run and the
loader is unchanged apart from the added designated array/range checks.
Context vs `xpm-possessions-v3`: xpm codes `offense_home` from the designated
home, so exact validation compares the designated coding — **0 mismatched
cells over 4,038,031 overlapping possessions across all 19 seasons with xpm
files**; the panel's recoded `offense_home=0` differs from xpm on exactly the
34,433 overlapping neutral possessions (offense_home column only, explained
by the recode). (2002, 2003, 2011, 2013, 2017 have no xpm file; overlap 0 by
construction there.) Luck drift (luck − raw, pp100) ranges −0.17…+0.10 by
season and is unchanged from v1 (only context changed). Per-season timed
loads below are single-season subprocesses including the prior-season
prior-only load needed for luck hats (RSS = subprocess peak, MiB, darwin
bytes); "xpm mism." is the designated-coding mismatch count.

| Season | Stratum | Poss. | Regular | Stable | Ctx cov. | Neutral unk. | No-prior | Luck adj. poss. | Luck drift pp100 | Load s | RSS MiB | xpm overlap | xpm mism. |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2002-03 | continuous_490 | 215724 | 215724 | 188234 | 1.00 | 0 | 1172 | 61294 | -0.1347 | 4.00 | 1048 | 0 | 0 |
| 2003-04 | continuous_490 | 213025 | 213025 | 185418 | 1.00 | 0 | 1169 | 61501 | -0.1698 | 5.57 | 1085 | 0 | 0 |
| 2004-05 | canonical_history | 236100 | 221348 | 203465 | 1.00 | 0 | 1286 | 72455 | -0.0526 | 6.39 | 1199 | 203465 | 0 |
| 2005-06 | canonical_history | 238914 | 223033 | 205754 | 1.00 | 0 | 1308 | 74787 | -0.0453 | 6.72 | 1219 | 205754 | 0 |
| 2006-07 | canonical_history | 237965 | 223928 | 204981 | 1.00 | 0 | 1287 | 75443 | -0.0784 | 6.30 | 1218 | 204981 | 0 |
| 2007-08 | canonical_history | 240991 | 225738 | 209831 | 1.00 | 0 | 1300 | 77382 | +0.0993 | 6.49 | 1241 | 209831 | 0 |
| 2008-09 | canonical_history | 240599 | 225362 | 209819 | 1.00 | 0 | 1304 | 77830 | -0.0273 | 6.28 | 1225 | 209819 | 0 |
| 2009-10 | canonical_history | 242075 | 227352 | 211229 | 1.00 | 0 | 1302 | 77680 | -0.0113 | 6.69 | 1236 | 211229 | 0 |
| 2010-11 | canonical_history | 239514 | 225178 | 208010 | 1.00 | 0 | 1296 | 76240 | +0.0503 | 7.02 | 1215 | 208010 | 0 |
| 2011-12 | continuous_490 | 179997 | 179997 | 156703 | 1.00 | 0 | 979 | 56337 | -0.1700 | 5.80 | 1061 | 0 | 0 |
| 2012-13 | canonical_history | 237760 | 222348 | 206729 | 1.00 | 0 | 1285 | 77594 | +0.0876 | 6.28 | 1197 | 206729 | 0 |
| 2013-14 | continuous_490 | 230302 | 230302 | 200672 | 1.00 | 0 | 1218 | 78697 | +0.0233 | 6.57 | 1209 | 0 | 0 |
| 2014-15 | canonical_history | 244903 | 229660 | 211890 | 1.00 | 0 | 1296 | 85311 | +0.0515 | 7.15 | 1187 | 211890 | 0 |
| 2015-16 | canonical_history | 248198 | 232336 | 215087 | 1.00 | 0 | 1292 | 89632 | -0.0389 | 6.70 | 1298 | 215087 | 0 |
| 2016-17 | canonical_history | 248370 | 233493 | 215884 | 1.00 | 0 | 1287 | 96313 | -0.0823 | 6.87 | 1258 | 215884 | 0 |
| 2017-18 | training_only_partial_season | 204330 | 204330 | 178020 | 1.00 | 0 | 1053 | 80912 | -0.0004 | 6.05 | 1153 | 0 | 0 |
| 2018-19 | canonical_history | 256845 | 241195 | 223686 | 1.00 | 0 | 1286 | 107976 | +0.0615 | 6.42 | 1284 | 223686 | 0 |
| 2019-20 | canonical_history | 225227 | 209182 | 195128 | 1.00 | 0 | 1123 | 99030 | -0.1283 | 6.69 | 1147 | 195128 | 0 |
| 2020-21 | canonical_history | 229190 | 212852 | 200256 | 1.00 | 0 | 1157 | 101425 | +0.0830 | 6.33 | 1119 | 200256 | 0 |
| 2021-22 | canonical_history | 256017 | 239501 | 223043 | 1.00 | 0 | 1306 | 115246 | -0.1032 | 6.69 | 1298 | 223043 | 0 |
| 2022-23 | canonical_history | 256456 | 240280 | 224039 | 1.00 | 0 | 1292 | 114132 | +0.0734 | 7.05 | 1290 | 224039 | 0 |
| 2023-24 | gold | 255337 | 240310 | 223264 | 1.00 | 0 | 1299 | 114058 | +0.0473 | 7.01 | 1294 | 223264 | 0 |
| 2024-25 | gold | 254727 | 238656 | 221940 | 1.00 | 0 | 1289 | 118264 | +0.0275 | 7.48 | 1287 | 221940 | 0 |
| 2025-26 | silver | 259549 | 243414 | 223996 | 1.00 | 0 | 1305 | 120368 | +0.0629 | 6.90 | 1335 | 223996 | 0 |

## Verification

- Follow-up (post-review): `pytest -q tests/test_m12_v2_panel.py` — 9 passed
  (synthetic, data-free, incl. range/game-context/cache-version tests);
  `ruff check .` clean; `ruff format --check .` clean (1247 files);
  `mypy src` clean (319 files). Full suite was not rerun for the follow-up
  per lead instruction (it passed at the reviewed commit: 3134 passed,
  6 skipped; the follow-up changes only the additive module + its tests).
- No existing `src/` file modified (additive module + tests + one script).

## Deviations and open risks

- 2002 empty seed kept per lead decision (disclosed, `luck_seed_empty`
  audit flag true only for 2002); for 2004-target folds 2003 is loaded
  prior-only exactly as #547 did. Seeding 2002 from bronze 2001 would change
  28.4% of 2002 luck values (reviewer-quantified) but is outside spec §5
  folds.
- xpm validation is a provided fail-closed function exercised in the real run
  (on the designated coding, per the neutral recode above), not an automatic
  step inside `load_panel_v2` (which instead fail-closed aligns context keys
  to panel possessions); seasons without xpm files are covered by the
  alignment assert only.
- Downstream must pin the v2 cache-manifest SHA-256 (above); the loader does
  not authenticate manifests, so a consistently re-hashed tampered cache
  would load (review finding 3 — pinning is the mitigation).
- 2017 quarantine is month-concentrated (Oct/Nov); keep the stratum label,
  never evaluate on 2017, and consider month sensitivity in prior fits.
- Bronze 1996–2001 registration pins are scout-verified manifest hashes;
  emission/load-back of 1997–2001 was inferred, not run (only 1996 in S01).
- The emission script was `ruff format`-formatted after the real emission run;
  formatting changed whitespace only (destination now exists, so the run itself
  is exclusive-create protected and was not repeated).
