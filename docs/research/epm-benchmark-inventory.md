# Permitted EPM rating and game-forecast benchmark inventory (#225)

> **Status: REGISTERED FOR ARCHIVED PUBLIC `/epm` PLAYER RATINGS (2026-11-30); GAME-FORECAST HEAD-TO-HEAD MARKED `UNAVAILABLE` PENDING SEPARATE PERMISSION VERIFICATION.**
> This document fulfills [#225](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/225) under [#212](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/212), aligned with [#213](epm-fidelity-audit-and-readiness.md)'s readiness criteria. **Zero new or unpinned EPM rating or game-forecast values were opened or parsed to write this document.** §4.1–§4.2 govern post-freeze player-rating diagnostics in `#227` on permitted archived public `dunksandthrees.com/epm` captures; §4.3 remains conditional and inactive unless the maintainer separately verifies written permission covering game predictions and pre-tip capture.

**Evidence class:** Original (governance and contract design) and Documented/Experimental (repository permission records and file-level metadata only). All external EPM benchmarks remain **post-freeze diagnostics only** under [ADR-0001](../DECISIONS.md#adr-0001--methodology-replication-rather-than-output-imitation).

---

## 1. Permission and rights audit

### 1.1 Existing recorded permission (Documented)

From [docs/data-sources.md](../data-sources.md) (ledger entry for Dunks & Threes, line 37):

> *"The site terms prohibit automated copying and electronic storage without written permission. **Permission record (2026-11-26):** the maintainer reports express written permission from Dunks & Threes to obtain and privately store EPM for this project, non-commercial use only. The maintainer holds the permission text, which is not in the repository. EPM is used only for post-freeze agreement diagnostics (#40), never for training, calibration, selection or tuning. Ratings stay under `data/`, and the repository holds aggregate agreement statistics only, attributed to dunksandthrees.com."*

### 1.2 Coverage matrix by benchmark input type

| Input type | Covered by 2026-11-26 record? | Storage & attribution limits | Status for `#227` |
| --- | --- | --- | --- |
| **Archived public `/epm` player ratings (Internet Archive `id_` captures)** | **Yes (Verified)** — used in `#40` (2021–25) and `#42` D1 (2025–26). | Private local storage under `data/raw/epm-wayback/`; repo holds aggregate statistics only; attributed to `dunksandthrees.com`; non-commercial; zero training/selection use. | **Permitted** for post-freeze diagnostics on pinned captures. |
| **Additional mid-season archived `/epm` Wayback snapshots (for date-aligned historical series)** | **Needs maintainer confirmation** — same public page and archive mechanism as `#40`/`#42`, but no mid-season captures are currently pinned. | Same private storage, attribution, and non-commercial limits. | **Pending confirmation** before any new Wayback capture. |
| **Live daily `/epm` captures or subscriber/API historical rating downloads** | **Not verified** — site terms restrict automated copying; subscriber/API access involves potential spend or narrower license terms. | Requires explicit maintainer authorization and verification against the written permission text (which is private to the maintainer). | **Blocked / Unverified.** Do not fetch without explicit approval. |
| **Dunks & Threes game predictions (pre-tip spreads, win probabilities, forecast issue times)** | **UNVERIFIED / NOT COVERED by current record** — the 2026-11-26 ledger entry specifies "EPM" ratings only and makes no mention of game predictions, historical prediction tables, or contemporaneous capture of game pages. | Unknown until maintainer inspects the written permission text or requests expanded permission from Dunks & Threes. | **Unavailable** until verified; do not scrape or fetch. |

### 1.3 Maintainer confirmations needed before expanding `#225` scope

1. **Player-rating scope:** Does the 2026-11-26 written permission cover (a) additional historical Internet Archive captures of `dunksandthrees.com/epm` for mid-season date-aligned diagnostics, and/or (b) contemporaneous captures of the live public `dunksandthrees.com/epm` page during 2026–27?
2. **Game-prediction scope:** Does the existing written permission cover Dunks & Threes pregame margins/win probabilities, or should head-to-head EPM game-forecast comparison be formally marked **unavailable** in `#227`/`#228` (unless separate permission is requested by the maintainer)?
3. **Budget:** Confirm `$0` new spending (no paid API/subscription), consistent with `AGENTS.md` and `PROJECT_PLAN.md`.

---

## 2. Metadata-only inventory of existing local EPM captures

All 10 files currently on disk under `data/raw/epm-wayback/` were inspected by **file metadata only** (`ls`, `shasum -a 256`) combined with the metadata already recorded in [epm-agreement-protocol.md](epm-agreement-protocol.md) and [r1-holdout-access-log.md](r1-holdout-access-log.md). **No unpinned file's rating values were read.**

| Filename (`data/raw/epm-wayback/`) | Bytes | SHA-256 (prefix) | Season | Recorded form & variant | Recorded data date | Pin / exposure status |
| --- | ---: | --- | --- | --- | --- | --- |
| `20220703130813.html` | 334,565 | `ffe649f5…d7ab` | 2021–22 | `json` — **Season EPM** (regular) | Capture `2022-07-03` | Pinned & opened (`#40`) |
| `20230705024653.html` | 580,564 | `1e86fa8a…bbb1` | 2022–23 | `columnar` — **Season EPM** (regular) | Capture `2023-07-05` | Pinned & opened (`#40`) |
| `20240701155753.html` | 562,027 | `6db67c2c…f5df` | 2023–24 | `columnar` — **Season EPM** (regular) | Capture `2024-07-01` | Pinned & opened (`#40`) |
| `20250718200357.html` | 980,646 | `93189c0b…739e` | 2024–25 | `expected` — **Expected EPM** | `2025-06-22` (`game_dt`) | Pinned & opened (`#40`) |
| `20260702010514.html` | 1,886,449 | `cb94230a…e3a0` | 2025–26 | `expected` — **Expected EPM** (602 rows) | `2026-06-13` | Pinned & opened (`#42` D1) |
| `20260705153728.html` | 1,886,407 | `e2362ea5…6be9` | 2025–26 | `expected` (602 rows, metadata-only log) | `2026-06-13` | Unpinned sibling (not opened) |
| `20260711203420.html` | 1,887,839 | `3d408d1b…89e4` | 2025–26 | `expected` (602 rows, metadata-only log) | `2026-06-13` | Unpinned sibling (not opened) |
| `20260722045652.html` | 1,887,803 | `fa338f8e…ec76` | 2025–26 | `expected` (602 rows, metadata-only log) | `2026-06-13` | Unpinned sibling (not opened) |
| `20260926063812.html` | 1,888,616 | `500af02a…b66c` | 2025–26 | `expected` (602 rows, metadata-only log) | `2026-06-13` | Unpinned sibling (not opened) |
| `20260927063648.html` | 1,888,616 | `568217ec…5396` | 2025–26 | `expected` (602 rows, metadata-only log) | `2026-06-13` | Unpinned sibling (not opened) |

### Key metadata and vintage findings

1. **Variant mismatch across years:** Only **2024–25** and **2025–26** captures hold forward-looking **Expected EPM**. The 2021–22 through 2023–24 captures hold retrospective **Season (Actual) EPM (regular season only)**, which is **not** like-for-like with BIL's two-season Expected Impact (including playoffs).
2. **Date alignment gaps:** Even on the two Expected EPM captures, `#40` and `#42` D1 compared `2025-06-22` against BIL `2025-07-01` (9-day gap) and `2026-06-13` against BIL `2026-07-01` (18-day gap). With `#43` daily refresh artifacts, BIL can now emit exact `as_of = game_dt + 1 day` snapshots (matching EPM's documented same-date exclusion) for strict `0-day` alignment on any verified Expected EPM snapshot.
3. **Exposure boundary:** All 5 pinned captures (`2021–22` through `2025–26`) have already been opened in `#40` or `#42` D1. Any genuinely unexposed external rating diagnostic requires a **2026–27** snapshot captured and pinned **after** `#226` freezes the candidate.
4. **Game-prediction inventory = `0` captures:** There are **zero** local captures of Dunks & Threes game IDs, pre-tip forecast issue times, predicted margins, or win probabilities. Note also that [epm-methodology.md](epm-methodology.md) documents that Dunks & Threes's historical 2001–02..2022–23 backtest overlaps its own SPM training window (with 2001–05 as an explicit exception), and only 2024–25 and 2025–26 are described as contemporaneous — neither of which has independently timestamped pre-tip receipts in BIL.

---

## 3. Unavailable head-to-head components (honest disclosure)

Based on currently verified rights and artifacts, the following head-to-head components are **UNAVAILABLE** and must be reported as `UNAVAILABLE` in `#227` and `#228` unless new permitted contemporaneous data are established beforehand:

1. **Historical pre-tip EPM game-forecast head-to-head (2021–26):** No permitted archive of contemporaneous pre-tip EPM margins/win probabilities with verified issue timestamps exists in BIL. Reconstructed or undated post-hoc predictions cannot satisfy `#225`'s falsification clause (*"If snapshots are mismatched, forecasts are post-tip or permissions insufficient, do not claim direct parity"*).
2. **Prospective 2026–27 EPM game-forecast head-to-head:** Unavailable unless the maintainer verifies written permission covering Dunks & Threes game predictions and approves a separate timestamped pre-tip capture protocol.
3. **Mid-season date-aligned historical Expected EPM series (2024–26):** Currently uncaptured; feasible via Wayback only if the maintainer confirms permission scope in §1.3 and a metadata-only capture selection rule is frozen before reading values.

---

## 4. Matched benchmark contract

§4.1–§4.2 are registered for `#227` post-freeze player-rating diagnostics on permitted archived public `dunksandthrees.com/epm` captures. §4.3 is conditional and remains inactive unless §1.3 game-prediction permission and pre-tip capture are separately verified.

### 4.1 Hard isolation rule (ADR-0001)
- External EPM ratings and (if ever permitted) game forecasts are **strictly post-freeze diagnostics**.
- `#227` verifies the frozen `#226` candidate manifest SHA-256 and commit SHA **before** opening any unexposed EPM capture.
- EPM values stay under gitignored `data/`; only aggregate metrics, counts, and manifest digests enter the repository, attributed to `dunksandthrees.com`.

### 4.2 Player-rating alignment contract (like-for-like)
- **Variant matching:**
  - Primary: BIL `Expected Impact` vs. Dunks & Threes `Expected EPM` (`expected` form only).
  - Secondary / retrospective (optional): BIL `Actual Impact` (`#41`) vs. Dunks & Threes `Season EPM` (`json`/`columnar` regular-season captures). Never pool mismatched variants into one headline correlation without splitting them.
- **Time alignment:**
  - Pair each EPM capture's `game_dt` with BIL's exact `as_of` date immediately following `game_dt` (so both include games through `game_dt` and exclude `as_of`, matching EPM's documented same-date exclusion). Report exact `epm_data_date`, `capture_timestamp`, `bil_as_of`, and `lag_days`.
  - If an exact daily BIL snapshot is unavailable (e.g., comparing against frozen block snapshots), report `lag_days` explicitly and mark the comparison `date_offset` rather than `date_aligned`.
- **Cohorts & slices:**
  - Primary: matched NBA `player_id` with BIL `window_possessions >= 1000`.
  - Required slices: `1,000–2,999` poss, `>= 3,000` poss, all matched players (no threshold), cold/intercept-fallback (`box_history = False`), pre-cutoff shot volume / role bands, and age bands (using `#217` pinned birthdates, with explicit `missing_age` slice).
  - Report unmatched counts (`epm_only`, `bil_only`), dropped missing-value rows, and multi-stint aggregations.
- **Metrics & uncertainty:**
  - Offense, defense, and total: Pearson `r`, Spearman `ρ`, MAE, RMSE, mean signed bias (`BIL − EPM`), top-25 and top-50 overlap, plus paired `EI − SPM prior` delta.
  - Signs checked directly against documented conventions (`positive defense = points prevented`); never flip signs post hoc.
  - 95% confidence intervals via **2,000 player-cluster bootstrap resamples** (fixed seed registered at freeze).

### 4.3 Game-forecast head-to-head contract (conditional — active only if §1.3 permission + pre-tip capture are verified)
- **Eligibility:** Every scored game must have (a) an official NBA `game_id`, (b) verified `actual_tip_at`, and (c) independently timestamped receipts proving `generated_at <= frozen_at < actual_tip_at` for **both** BIL and EPM forecasts (plus `hca` and `team_daily` baselines). Any post-tip or undated forecast is excluded and reported in the missingness denominator.
- **Neutral-site and schedule hygiene:** Tag every game `verified_nonneutral`, `verified_neutral`, or `unknown_venue`; report neutral/unknown strata separately and exclude unverified home/away games consistently across all compared models.
- **Disclosure of inputs:** Separately disclose game-agnostic vs. game-optimized BIL variants and minutes/availability sources (`#44` box-only vs. `#170`/`#224` availability-aware) alongside EPM's contemporaneous forecast origin.
- **Metrics & uncertainty:** Margin MAE and RMSE, win-probability log loss, Brier score, calibration intercept/slope, and coverage rate, with paired 95% **game-cluster** and **Monday-start week-cluster** bootstrap intervals (2,000 draws).
