# Historical bronze backfill, 1996–97 through 2001–02

[#491](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/491) extends the reconciled play-by-play, shot-chart, and box-score archive back to the earliest digitized NBA PBP season. The five new seasons (1996–97 to 2000–01) are pinned, built with the reviewed `same-clock-v1` and `free-throw-miss-v1` rules, and admitted under the new **`bronze_historical_pbp`** tier ([ADR-0068](../DECISIONS.md#adr-0068--bronze-historical_pbp-tier-for-19962002-pbp-seasons-491)): every accepted game passes all 26 hard per-game checks, the season floors are 85% coverage per season type and 0.5% whole-season unresolved possessions, and the gold verdict is disclosed unchanged. 2001–02 and 2002–03 (built earlier) classify bronze-eligible under the same contract. No season needed the falsification fallback to box-only: the worst season reaches 89.9% / 94.4% coverage.

## Coverage and bronze eligibility

Bronze classification is from `scripts/season_quality.py --run-checks --bronze` over all seven seasons (`data/processed/quality/issue-491-v1/`); `invariants_failed = 0` for every season. Each row shows accepted over expected games; the remainder is quarantined and contributes zero modeling exposure. Unresolved denominator includes parser-excluded possessions.

| Season | Pilot build | Source snapshot | Regular | Playoffs | Unresolved | Bronze role |
| --- | --- | --- | ---: | ---: | ---: | --- |
| 1996–97 | `issue-491-two-rules-v4` | `snapshot-v1` | 1,069 / 1,189 (89.9%) | 68 / 72 (94.4%) | 333 / 209,900 (0.159%) | Bronze eligible (gold: fails hard limits) |
| 1997–98 | `issue-491-two-rules-v4` | `snapshot-v1` | 1,113 / 1,189 (93.6%) | 65 / 71 (91.5%) | 349 / 217,858 (0.160%) | Bronze eligible |
| 1998–99 | `issue-491-two-rules-v4` | `snapshot-v1` | 684 / 725 (94.3%) | 66 / 66 (100%) | 176 / 136,566 (0.129%) | Bronze eligible (lockout season) |
| 1999–00 | `issue-491-two-rules-v4` | `snapshot-v1` | 1,149 / 1,189 (96.6%) | 73 / 75 (97.3%) | 419 / 232,569 (0.180%) | Bronze eligible |
| 2000–01 | `issue-491-two-rules-v4` | `snapshot-v1` | 1,139 / 1,189 (95.8%) | 66 / 71 (93.0%) | 363 / 225,420 (0.161%) | Bronze eligible |
| 2001–02 | `issue-53-two-rules-v1` | `batch4-v1` | 1,152 / 1,189 (96.9%) | 63 / 71 (88.7%) | 447 / 225,687 (0.198%) | Bronze eligible (pre-existing build) |
| 2002–03 | `issue-53-two-rules-v1` | `issue-105-v1` | 1,172 / 1,189 (98.6%) | 85 / 88 (96.6%) | 91 / 234,446 (0.039%) | Bronze eligible (pre-existing build) |

The unresolved share exceeds the gold 0.1% limit in every new season (0.129–0.180%) — that is precisely the disclosed bronze tolerance (limit 0.5%), and why these seasons stay out of gold training. Systematic missingness flags (`data/processed/quality/issue-491-v1/flags.csv`) include a Charlotte (1610612766) unresolved-offense concentration in every season 1996–97 through 2001–02 (absent in 2002–03; the same pattern already flagged for 2001–02) and quarantine concentration by team/player-minutes in 1996–98; any primary RAPM use of a bronze season needs the per-use missingness assessment ADR-0022 requires.

## What the early files required (parser v8/v9)

The 1996–97 V2 files omit period-start markers in 227 games (19.1% of the regular season; 20/20/16/1 games in the following seasons). The pinned pbpstats parser crashed on the resulting jump-ball-first items (`parser_error`/`AttributeError`, 225 games in 1996–97), and normalize then rejected them (`missing_period_start`). Parser v8 lets a jump ball at the full period clock establish the period — starters inferred through the existing chosen-starters machinery, games labeled `jumpball_period_start` — and parser v9 treats duplicate period-start rows at the same full clock as inert (`duplicate_period_start`, 14 games in 1996–97, 12 of them playoffs, where the duplicates alone would have failed the bronze playoff floor) and intersects the V3 archived order with V2 keys (1996 V3 carries a synthetic `actionNumber=0` absent from V2). Every new branch was previously an unconditional quarantine: rebuilding 1996–2000 from v8 to v9 lost zero accepted games and left every common accepted game's event/possession/stint/lineup/score-allocation rows identical (compared excluding ingestion timestamps), gaining 13 games. The `same-clock-v1` rule applied in 6/6/2/1/1 games per season (declined/rejected counts in each manifest); `free-throw-miss-v1` applied in none (the bare-FT defect pattern does not occur in these files).

Remaining 1996–97 quarantines (124 games): `player_plus_minus_mismatch` 28, `invalid_lineup_player` 21, `parser_error` 22, `unknown_possession_offense` 20, others ≤7. Later seasons are dominated by `unknown_possession_offense`, `player_plus_minus_mismatch`, and V3 score/substitution mismatches — the same failure families as 2001–04, not early-format breakage.

## Canonical stable-lineup rows

Each output is `data/processed/<season>/issue-491-rows-v1` (canonical variant, manifest-pinned to the pilot above), plus 2001–02 from its existing pilot. Model rows are eligible stable-lineup possessions.

| Season | Model rows | Build ID prefix |
| --- | ---: | --- |
| 1996–97 | 179,580 | `168695b17679` |
| 1997–98 | 184,788 | `6c872973b875` |
| 1998–99 | 115,577 | `60eeaf418666` |
| 1999–00 | 198,776 | `a834e34c9746` |
| 2000–01 | 193,583 | `bffcb539474e` |
| 2001–02 | 193,922 | `cadcee3a1689` |

All six row sets carry `no_livedata` and `no_datanba` throughout: no liveData starters, no data.nba offense relabels, and V3 period-score disputes cannot be adjudicated (they quarantine). Bronze rows are segregated by construction — no gold pin list admits these seasons — and any bronze RAPM fit must say so.

## Shotdetail and box-score continuity

Shotdetail joins are effectively complete in accepted games: every V2 field-goal attempt (types 1+2) in an accepted game has a matching `shotdetail` row in all five new seasons (2000–01 regular: 183,606 of 183,608; all other season/type cells 100%). Box-score continuity is exact: Bill Mill team logs contain every scheduled game in every season — 29 teams, 1,189 regular-season games (725 in the 50-game lockout season) plus playoffs — so box-based priors and quarantined-PBP seasons' box tables are continuous back to 1996–97. The 1996 players are the same NBA `person_id` space as later seasons (e.g. Jordan 893, Malone 252 at the 1996–97 boundary), which is what makes the Era-1 tail crosswalk in [#492](pre-1996-box-source-audit.md#4-identity-continuity) auditable.

## Evidence corroboration

Bentes lineup evidence (pinned per season, §Verification) agrees essentially perfectly: lineup time share 1.0 in every season (1999–00 lowest game 99.965%), covering all accepted games in all five seasons. Inferred starters agree with Bentes in 51 of 54 team-periods (three disagreements: two in 1997–98 overtime, one in 1998–99). pbpstats.com possession counts exist only from 2000–01 at this revision; there they match exactly in 1,099 of 1,205 games (within 2 in 1,170; counted 221,967 vs pbpstats 222,176). These feeds share upstream NBA data and corroborate archiving/parsing, not external truth.

## Verification and runtime

- `pilot check` passes 26 of 26 invariants for all five v4 builds; the season-quality sweep above ran the same checks (`invariants_failed = 0` per season) and classified all seven seasons bronze-eligible / gold-fails-hard-limit.
- Parser v8→v9 invariance: zero accepted games lost across 1996–2000; common accepted games' rows identical in all five compared tables.
- Sources are pinned in `src/bil/data/pilot_sources.py` (Shufinskiy revision `46488f0f8e1cab58fc1256511ea808166a443a15`, Bill Mill partitions by ending year, Bentes `lineup_stats` assets) and cross-checked against the #51 coverage registers (`docs/research/nba-feed-coverage-*.csv`, measured rows added for 1996–2000). Snapshot SHA-256 pins: capture manifests under `data/raw/<season>/snapshot-v1/` and evidence under `issue-491-evidence-v1/` (Bentes-only 1996–99; pbpstats added 2000–01).
- Pilot manifest SHA-256 pins for replay (a fresh rebuild records new ingestion timestamps, so its manifest digest can differ):

```text
1996-97  67e4363de7bd4b2973fa572f2e621f3a98f86d2b2ee89853ee04d86dae0aa3c8
1997-98  99d9502d9fb81ea2e8bd7029872f5cc2c514c75ba019a244f401129a5127e27d
1998-99  16b4b96a97d2f8468bb3af2b99baea0858c58f3bdc07837bfec0242607fc6b09
1999-00  43e6f9188924cc4d77f95d4c91bb3f91b624aef80f2f1d421071bfa9471b2002
2000-01  d4cb41f0c6f8bb06a1a33358e2ce81c7ccd86480c5ce933ef98917496c2d1b34
```

```sh
uv run python -m bil.data.pilot build data/raw/1996-97/snapshot-v1 data/processed/1996-97/issue-491-two-rules-v4 \
  --code-commit 35b57de63d76bbb2d11ef6cd2bdd54c10a9cb10a --same-clock-rule --free-throw-miss-rule
uv run python -m bil.data.pilot check data/processed/1996-97/issue-491-two-rules-v4 data/raw/1996-97/snapshot-v1
uv run python -m bil.data.pilot evidence data/processed/1996-97/issue-491-two-rules-v4 \
  data/raw/1996-97/snapshot-v1 data/raw/1996-97/issue-491-evidence-v1
uv run python scripts/season_quality.py data/processed/quality/issue-491-v1 --run-checks --bronze \
  --build data/processed/1996-97/issue-491-two-rules-v4 data/raw/1996-97/snapshot-v1  # …repeat per season
uv run python -m bil.data.rapm_rows data/processed/1996-97/issue-491-two-rules-v4 \
  data/processed/1996-97/issue-491-rows-v1 --variant canonical \
  --pilot-manifest-sha256 67e4363de7bd4b2973fa572f2e621f3a98f86d2b2ee89853ee04d86dae0aa3c8 \
  --code-commit "$(git rev-parse HEAD)"
```

NBA source data are attributed to **NBA.com**. The local archives, derived tables, and receipts remain in private noncommercial research storage. The [source ledger](../data-sources.md) documents terms and unresolved wider-use rights. This report contains aggregate counts only. No model was fitted on bronze rows in this change; the 2025–26 confirmatory holdout stays reserved and untouched.
