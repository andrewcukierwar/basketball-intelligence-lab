# Issue #492 tractable scope: audit repairs, Era-1 canonicalizer, 1993–96 hardening, contract amendments

Scope executed 2026-12-13 under the Opus audit of #492: items 1–4 of the
tractable-scope brief. **No network access, no capture-script execution, and
no external fetch** — the canonicalizer is offline/fixture-tested against
the capture script's stored-verbatim format, and all data work is read-only
on the locally pinned 1993–96 processed files. The 1946–93 game-level
segment remains **blocked-external** on the maintainer pilot #502.

## 1. Audit doc fixes (`pre-1996-box-source-audit.md`)

All numbers below were re-verified with read-only DuckDB queries on the
pinned processed parquets (`nba-native-sdv-v1` / `espn-sdv-v1`) before
writing. Native-minus-ESPN points by season type:

| Season | Regular Δpts (games nat/espn) | Playoffs Δpts (games nat/espn) | Total |
| --- | --- | --- | --- |
| 1993–94 | +971 (1,107 / 1,102) | 0 (77 / 77) | +971 |
| 1994–95 | +254 (1,107 / 1,107) | +214 (73 / 72) | +468 |
| 1995–96 | +949 (1,189 / 1,184) | +188 (68 / 67) | +1,137 |

- §2.3 `:66` attribution corrected: 1994–95 **+468 = +254 regular (all
  Minnesota/Darrick Martin) + 214 playoffs** (the one missing ESPN playoff
  game HOU 113 / ORL 101, native `0049400073`); 1995–96 **+1,137 = +949
  regular + 188 playoffs** (missing SEA 101 / SAC 87, native
  `0049500026`).
- ESPN playoff shortfalls added at §2.3: **72 vs 73 (1994–95), 67 vs 68
  (1995–96)**; 1993–94 playoffs complete.
- Labelled gaps added (§2.3): **ABA/NBA `person_id` continuity out-of-scope
  unmeasured** (contract §7 canaries Erving/Barry untested); **team
  ratings/schedules not audited as own sources** (`LeagueDash*` pre-1996
  reach unverified); **team TOV 1973–74 still to verify** in the pilot.
- §4 Charlotte decision recorded (see §3 below); §5 lists the new
  hardening artifacts.

Reproduction (read-only):

```sql
-- points by season/type, native minus ESPN (ESPN played rows only)
SELECT n.season_start_year, n.season_type, sum(n.pts) - sum(e.pts)
FROM (SELECT season_start_year, season_type, sum(pts) pts
      FROM read_parquet('…/nba-native-sdv-v1/historical_box_player.parquet') GROUP BY ALL) n
FULL JOIN (SELECT season_start_year, season_type, sum(pts) pts
      FROM read_parquet('…/espn-sdv-v1/historical_box_player.parquet')
      WHERE NOT did_not_play GROUP BY ALL) e USING (season_start_year, season_type)
GROUP BY ALL ORDER BY 1, 2;
```

## 2. Offline LeagueGameLog canonicalizer (`src/bil/data/historical_box_era1.py`)

New sibling module (the pinned v1 SDV canonicalizer in
`bil.data.historical_box` stays byte-stable; the LeagueGameLog schema is a
distinct versioned `era1-leaguegamelog-v1`). It consumes verbatim payloads
in the capture script's stored format (`resultSets[LeagueGameLog]`
headers/rowSet) — fixture-tested, no network, no capture execution.

- **Era null-map (contract §2):** pre-1951 minutes NULL with
  `minutes_state=missing_not_recorded`, `feature_rate_basis=per_game_count`
  (never 0); REB total-only 1950–51..1972–73 (`reb_state=total_only`,
  oreb/dreb NULL); STL/BLK/OREB/DREB pre-1973–74 NULL; player TOV
  pre-1977–78 NULL (team TOV 1973–74, flagged pilot-unverified in docs);
  FG3M/FG3A pre-1979–80 NULL; GS pre-1970–71 NULL. `fg2_pct` degrades to
  `fgm/fga` pre-3PT. Percentages are recomputed from counts and are NULL
  on missing/zero denominators.
- **Plus/minus:** canonical always NULL for Era-1 seasons
  (`plus_minus_state=era1_unavailable_null`), raw source value retained —
  placeholder zeros are never read as a real 0.
- **Identity gates (fail closed):** positive `PLAYER_ID` (player grain),
  positive `TEAM_ID`, era-parameterized 10-digit `game_id` (prefix
  002/004 by season type, season digits must match), header `SEASON_YEAR`
  agreement, and — when a team-season dim is supplied — a mapped
  franchise id. Season scope enforced to 1946–1995. Team-count sanity is
  era-parameterized (dim-derived maximum, else the 29-team Era-1 ceiling)
  via `validate_team_count_sanity`; there is deliberately **no birth-year
  gate** in this payload path (LeagueGameLog carries no birth data).
- Era constants are cross-checked against the capture script's
  `ERA_NULL_FROM`/`PLAYER_TOV_FROM`/`TEAM_TOV_FROM` in tests so the two
  null-maps cannot drift.

## 3. 1993–96 hardening (read-only inputs, new versioned artifacts)

Built by `bil.data.historical_box_era1.build_hardening_artifacts` into
`data/processed/historical-box/era1-hardening-v1/` (gitignored private
store; builder is reproducible from the pinned inputs):

- **`team_season_dim.parquet` — 83 rows** (27 + 27 + 29 team-seasons).
  **Charlotte decision:** pinned native files emit CHH under
  **1610612766** in all of 1993–96 (not playing-time …2740), so the dim
  maps source 1610612766 → franchise 1610612766, and pre-1993 …2740 rows
  map to the same franchise through the recorded decision row — one
  franchise, two historical source ids, chosen to stay consistent with
  the pinned native attribution rather than rewriting source ids.
- **`game_crosswalk.parquet` — 7,242 native team-games**, matched to ESPN
  on exact core-stat player lines (person_id join; fgm/fga/fg3m/fg3a/
  ftm/fta/oreb/dreb/ast/stl/blk/tov/pf/pts; `reb` excluded because ESPN
  `total_rebounds` disagrees with its own split, minutes excluded for
  format). A match requires a **unique best candidate with ≥½ the native
  players exactly matched**; ties/below-threshold/no-candidate stay
  flagged (`unmatched_ambiguous` / `unmatched_below_threshold` /
  `unmatched_no_candidate`), never guessed. The ≥½ rule was forced by the
  real data: the missing 1995 SEA/SAC game initially matched on a single
  coincidental line. Matched rows backfill native `game_date` + opponent
  via `apply_game_crosswalk_backfill` (leakage-safe: ESPN date/opponent
  only, no same-game stats enter features).

Per-season/type reconciliation (from `report.json`; points diff is over
**matched** team-games only):

| Season/type | Native team-games | Matched | Unmatched (no-cand/ambig/below) | Exact player matches | Δpts matched |
| --- | --- | ---: | --- | ---: | ---: |
| 1993 regular | 2,214 | 2,204 | 10 / 0 / 0 | 21,582 | 0 |
| 1993 playoffs | 154 | 154 | 0 / 0 / 0 | 1,463 | 0 |
| 1994 regular | 2,214 | 2,214 | 0 / 0 / 0 | 21,546 | **+254** (Martin) |
| 1994 playoffs | 146 | 144 | 2 / 0 / 0 | 1,382 | 0 |
| 1995 regular | 2,378 | 2,368 | 8 / 2 / 0 | 22,974 | 0 |
| 1995 playoffs | 136 | 134 | 0 / 1 / 1 | 1,307 | 0 |

The 1994 playoff unmatched pair is the missing HOU/ORL game; the 1995
playoff pair is `0049500026` (SEA ambiguous, SAC below-threshold at 1/12);
the 10 + 10 regular unmatched team-games are the 5 + 5 missing ESPN
regular games in 1993–94 / 1995–96. In matched games, 2,705 native player
rows have no exact ESPN counterpart (and 2,702 ESPN rows conversely) —
driven by ESPN `person_id`-NULL rows (2,322 played rows league-wide in
the tail, unjoinable by construction) and the 35 zeroed Darrick Martin
rows; the +254 matched-games points diff isolates the Martin defect
exactly, matching the §2.3 audit accounting.

**Exact differing-field list (native vs ESPN canonical):** native rows
carry NULL `game_date`, `espn_game_id`, `athlete_id`,
`source_opp_team_id`, `opp_team_abbr`, `starter` (the crosswalk fills the
first/opponent fields); ESPN rows carry NULL `nba_game_id` and NULL
`person_id` on unresolved athletes. `source_team_id` namespaces differ
(NBA 16106127xx vs ESPN small ints); `team_abbr` vocabularies differ
(CHH↔CHA, GOS↔GS, UTH↔UTAH, PHL↔PHI, SAN↔SA, NJN↔NJ, NYK↔NY, WAS↔WSH);
minutes are decimal native vs whole-minute ESPN (except the 35 Martin
NULLs); `plus_minus` is canonical-NULL in both (native numeric `0`
placeholder, ESPN string `'0'`); ESPN `reb` totals disagree with their
own o/d split (excluded from matching, above).

**Immutability:** SHA-256 of all five pinned v1 files (both processed
parquets, both `report.json`s, ESPN crosswalk) taken before and after
every run in this work — **byte-identical** (hashes in the handoff).
Inputs were opened read-only throughout; the only writes are the new
`era1-hardening-v1/` artifacts in this worktree's `data/`.

## 4. Contract amendments + ADR-0076

`docs/research/tiered-historical-impact-contract.md`: §2 gains the
pre-minutes per-game-count head definition (with missing-rate states and
appearance exposure), the 1950–73 total-REB feature path, and the
**normative mask-aware router specification that explicitly bans
`spm.LinearPrior` mean-imputation on the Era-1 path** (router = mask →
most-specific pre-trained masked head; intercept-only flagged fallback);
§4 gains the disclosed 1951–52 exposure-weight switch (appearances →
minutes) and per-mask-class bridge scales; §5 gains mask-class bands
(pre-1951 widest by construction); §6 gains the frozen box-withholding
bridge **design**; §7 records the resolved 1993–96 Charlotte/dim/
crosswalk status with ABA canaries still untested. **ADR-0076** appended
to `docs/DECISIONS.md` (append-only, after ADR-0075) records the decision.

## 5. Stretch (router/head implementation + bridge simulation): specified, not implemented

Items 1–4 consumed the bounded scope, and no Era-1-native training labels
exist yet (contract §3: Era-1 deployment is backward extrapolation until
Era-1 labels exist), so implementing/training masked heads now would
fabricate the very precision the contract forbids. Delivered instead: the
complete router specification (contract §2), mask-class band rules (§5),
and the frozen box-withholding bridge protocol (§6) — applying sub-era
masks to 1996+ data and checking band widening/coverage — ready for a
follow-up issue (lead to file) once Era-1 labels or the #502 capture land.
The modern `LinearPrior` path is untouched and remains Era-2/3-only.

## Remaining blocked-external / follow-up

1. **#502 maintainer pilot** (1946–47 / 1973–74 / 1993–94 `LeagueGameLog`
   captures under ADR-0051) — decides whether 1946–93 game grain exists at
   all via the official route; then the full ~200-request capture. The
   canonicalizer in §2 is ready to ingest that output unchanged.
2. **ABA source + identity decision** (separate permitted source; Erving/
   Barry canaries) — nothing here supplies it.
3. **Bronze BPM build** (1996–2002 extension, contract §6 deferred) —
   separate issue-sized versioned build; blocks the W1 bronze bridge.
4. Pilot verifications: team TOV from 1973–74, `LeagueDash*` pre-1996
   reach, PLUS_MINUS placeholder audit per season.
5. **Era-1 router/head implementation + box-withholding bridge execution**
   (item 5 above) once labels/capture exist.

## Verification

- Targeted historical suite: **76 passed** (57 baseline: historical_box +
  capture_era1 + historical_tier + bridge_validate; +19 new era1 tests:
  sub-era null-map boundaries 1946/1950/1951/1972/1973/1977/1979/1993,
  plus-minus null, identity-gate failures, dim mapping gate, capture
  constant sync, Charlotte dim decision, crosswalk exact/unmatched/
  ambiguous/below-threshold + backfill, artifact immutability hashes).
- `ruff check` + `ruff format --check` clean on touched code; `mypy`
  strict clean on `src/bil/data/historical_box_era1.py`.
- Real-data hardening run reproduced every number in §1/§3 from the
  pinned files (builder CLI in the module docstring path
  `harden-1993-96`); pinned-file SHA-256 identical before/after.
