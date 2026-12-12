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

- **Witnessed sources only for forecasts.** Strict selection rejects
  `retrospective_date_proxy` and `unknown` source time bases even when the
  revision carries plausible published/capture-bound clocks. Historical
  pins stay descriptive manifest entries; they do not become measured
  forecast inputs.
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
bronze only as `bronze_historical_pbp` (1996-97…2001-02); neither is pooled
into the 24,304 base. Spot denominator: 2021-22 box 1,306/1,323 schedule
games, matchup intersection 1,305/1,306.

## Reproduction

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_manifest.py tests/test_evaluation.py -q
"$ROOT/.venv/bin/ruff" format --check .
"$ROOT/.venv/bin/ruff" check .
PYTHONPATH=src "$ROOT/.venv/bin/python" -m mypy
PYTHONPATH=src "$ROOT/.venv/bin/python" scripts/m12_coverage.py \
  --data-root "$ROOT/data" --output <path outside the repository>
```

The script verifies manifest SHA-256 values for the feature tables,
matchup outputs and #490 segments (fail-closed) and prints
`feature_base=24304 matchup_both=11517 intersect=10042`.

## Limitations

Historical pins are retrospective proxies, not witnessed availability; the
witnessed pregame slot has no historical pin and falls back to the retained
schedule-based row. Matchup `visible_from` is null in the pin, so its lag
rule rests on the trailing-prior construction. Bronze seasons have no
game-context schedule denominator, so their rates are null, not zero.
