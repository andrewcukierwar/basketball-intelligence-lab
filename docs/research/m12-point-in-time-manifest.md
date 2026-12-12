# M12 point-in-time input manifest and coverage (#537)

Original engineering for [#537](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/537)
under the [BIL v1 research contract](m12-contract.md). Implementation:
`src/bil/evaluation/m12_manifest.py`; coverage receipt:
`scripts/m12_coverage.py`; tests: `tests/test_m12_manifest.py`. Snapshot
assembly (#539) and the benchmark (#536) are separate.

## What a manifest entry guarantees

Each entry maps one dated canonical revision to canonical game/team/player
keys and records source rights, content hash, release/capture clocks,
freshness rule, units, quality tier, fallback and missing reason. Entries
without traceable evidence are quarantined with a reason, never dropped
silently. Reused from `bil.evaluation.eligibility`: revision validation,
strict-rolling resolution, Eastern-midnight daily origin.

## Decisions (post-review, fail-closed)

- **Witnessed sources only for strict forecasts; labelled retrospective
  replays are distinct (ADR-0040).** Strict selection rejects
  `retrospective_date_proxy` and `unknown` source time bases even when the
  revision carries plausible published/capture-bound clocks. Historical
  evidence enters pinned replays only through `select_retrospective`,
  which requires a caller-supplied label, marks the result
  `mode="retrospective"`, and can never be silently promoted to strict.
  Missing-reason, postgame-field, disallowed-path, schedule-kind/family
  mismatch and duplicate-conflict rejections apply in both modes.
- **Real rows are mapped, not just declared.** Builders
  (`feature_entry_from_row`, `bronze_entry_from_row`,
  `schedule_entry_from_row`) map pinned `player_game` rows
  (`stream_revision`, `observed_date`), bronze game/game-stream rows
  (`revision`, capture-bound `available_at`, `finalized_at`; `actual_tip_at`
  is a clock, never a forecast field) and game-context rows to keyed
  entries with per-row content hashes. The coverage script builds them
  from the pinned files and records manifest digests and admitted/
  quarantined counts (schedule: 65,064 admitted, 0 quarantined; box
  2021-22: 27,700 admitted, 0 quarantined).
- **Missing is not measured.** Entries with a `missing_reason`, unknown
  availability, or invalid evidence are rejected/quarantined at selection,
  including for a hand-built `Manifest` that bypassed `build_manifest`.
- **Deterministic duplicate handling.** Distinct entries claiming the same
  (family, source, key, revision) are *all* quarantined as
  `conflicting_duplicate_canonical_revision` — no first-wins winner, so the
  result is input-order independent. Exact duplicates collapse to one.
- **Namespaced resolution.** Revision resolution is keyed by
  (family, source, canonical key), so distinct families under the same game
  key (e.g. box and lineup) are both preserved and a later box revision
  cannot evict an earlier lineup revision.
- **Postgame and path rejection.** Forecast inputs reject `home_final`,
  `away_final`, `finalized_at`, `actual_tip_at`, `played`, `*_final`,
  `actual_*`/`final_*`/`finalized*`/`outcome_*`/`postgame_*` field names and
  known outcome fields (`home_score`, `away_score`, …), plus disallowed
  path tokens (`outcomes`, `outcome`, `grading`, `held_out`, `postgame`,
  `scorer`) in the entry path, the source path, or
  `revision.source_artifact_id` when it contains a path.
- **Rating date required.** Without `rating_date`, the played-before gate
  cannot be enforced, so non-schedule rows are rejected
  (`rating_date_required_for_forecast`); schedule rows may still be
  selected. Same-day observations therefore cannot leak through a later
  same-day cutoff.

## Aggregate reconciliation (pinned artifacts, 2026-12-12)

| Quantity | Value |
| --- | --- |
| Feature base: distinct games in `features-v2-1-audited` `player_game` | 24,304 |
| Both-team-positive matchup games, matchup file seasons 2017–2025 | 11,517 |
| Intersection of the two above | **10,042** |
| Matchup-only difference | 1,475 (= 1,304 in file season 2017, which has no pinned features season, + 171 across file seasons 2018–2025 absent from that season's feature base) |
| Schedule denominator: distinct games in game-context v3 | 32,532 |

Both-team-positive means every team present in the matchup file has at
least one `partial_possessions > 0` row for the game. #490 is reported only
as a regular-only extension (2002-03, 2003-04, 2011-12, 2013-14) and #491
bronze only as `bronze_historical_pbp` (1996-97…2002-03); neither is pooled
into the 24,304 base. Spot denominator: 2021-22 box 1,306/1,323 schedule
games, matchup intersection 1,305/1,306.

Bronze accepted games are stream-quality `accepted` games present in
`possession.parquet` — quarantined games contribute no modeling exposure
and are reported separately (builds: `issue-491-two-rules-v4` for
1996-97…2000-01, `issue-53-two-rules-v1` for 2001-02/2002-03):

| Season | Accepted | Quarantined | Schedule denominator | Rate |
| --- | ---: | ---: | ---: | ---: |
| 1996-97 | 1,137 | 124 | — (ledger starts 2001-02) | null |
| 1997-98 | 1,178 | 82 | — | null |
| 1998-99 | 750 | 41 | — | null |
| 1999-00 | 1,222 | 42 | — | null |
| 2000-01 | 1,205 | 55 | — | null |
| 2001-02 | 1,215 | 45 | 1,260 | 0.9643 |
| 2002-03 | 1,257 | 20 | 1,277 | 0.9843 |

The labelled retrospective selector over each season's built bronze
manifest selects exactly the accepted games. Schedule quality is measured
from real columns: designated-home and venue known on all 65,064 team
rows, rest days known on 64,287 (777 first-in-season rows null);
forecast-excluded fields derived from the schema are the postgame columns
(`postgame_attendance`, `postgame_empty_reported`) and game-night coach
columns (6), and `head_coach_id` is known on 0 rows in this pin. Lagged
tracking counts measured players only (any non-null/non-NaN player-tracking
metric): 2015-16 476/478 box players, 2021-22 605/606.

## Reproduction

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_manifest.py tests/test_m12_coverage.py tests/test_evaluation.py -q
"$ROOT/.venv/bin/ruff" format --check .
"$ROOT/.venv/bin/ruff" check .
PYTHONPATH=src "$ROOT/.venv/bin/python" -m mypy
PYTHONPATH=src "$ROOT/.venv/bin/python" scripts/m12_coverage.py \
  --data-root "$ROOT/data" --output <path outside the repository>
```

The script verifies manifest SHA-256 values fail-closed for the feature
tables, matchup outputs, #490 segments, the game-context parquet,
lagged-tracking outputs, and bronze `game`/`game_stream`/`possession`
files, and prints `feature_base=24304 matchup_both=11517 intersect=10042`.

## Limitations

Historical pins are retrospective proxies, not witnessed availability; the
witnessed pregame slot has no historical pin and falls back to the retained
schedule-based row. Matchup `visible_from` is null in the pin, so its lag
rule rests on the trailing-prior construction. Bronze seasons before
2001-02 have no game-context schedule denominator, so their rates are
null, not zero.

In labelled historical replays, schedule rows may include derived rest and
standings. Use rows dated no later than the Eastern cutoff day and, when
supplied, the rating day. Any standings-through or previous-game date must
strictly precede the row's game date. This leaves the separate witnessed
schedule path available for genuinely known future fixtures.
