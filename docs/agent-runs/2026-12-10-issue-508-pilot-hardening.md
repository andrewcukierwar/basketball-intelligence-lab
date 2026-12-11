# Agent run: #508 pilot V3 guards, JumpBall patch scoping, bronze boundary docs

- **Date:** 2026-12-10
- **Status:** Awaiting review (Draft PR; do not merge)
- **Related issues:** #508 (parents #490/PR #496, #491/PR #503; complements #499)
- **Branch / commit / PR:** `fix/508-pilot-hardening` / Draft PR linked from #508

## Objective and authorized scope

Harden the pilot V3 paths from the #496/#503 adversarial reviews: restrict the V3-order
intersection to the synthetic `actionNumber=0`, season-gate the pre-2020 V3 rule pairs,
move period-start labels after dedup validation, scope the `StatsJumpBall` monkeypatch,
resolve the 2002–03 bronze boundary documentation, and fix stale ADR/test-count refs.
Constraints: 1 issue = 1 PR; do not silently break any freeze (checked, see below).

## Work completed

- `pilot.py` order: only `event_num == 0` is dropped when absent from raw; any other
  V3-only number raises `unresolved_event_order` before parsing. The guard is deliberately
  stronger than a remain-in-order filter (which the first V2-order parse could bypass):
  it fails closed deterministically, including ahead of opt-in retries, whose rescued
  streams never legitimately contain a V3-only event. Independent re-audit confirms zero
  non-zero V3-only events in pinned 1996–2000 (58/1/7/0/0 zero-event games), so no accepted
  game in that range changes; modern rebuilds will quarantine genuine discrepancies
  (e.g. 10 games in 2023–24) instead of silently dropping them - intended.
- `pilot.py` labels: `jumpball_period_start`/`duplicate_period_start` detection moved
  inside the try, after `deduplicate_events`, iterating the validated stream. Valid-game
  labels/warnings are unchanged (exact duplicates are field-identical); conflicting
  duplicates now quarantine as `conflicting_event_id` with no manufactured strata, and
  games failing earlier checks no longer carry pre-dedup strata.
- `pilot_v3_events.py`: the 15 #490 pairs moved from global `RULE_TYPES` to
  `PRE2020_RULE_TYPES`, applied only when the `game_id` encodes season_start < 2018
  (19xx pivot handled; malformed ids fail closed). Blank-subtype Violation/Timeout/
  Ejection now quarantine as `v3_unmapped_action` on modern seasons (tested at 2025–26).
  `EVENT_SOURCE_VERSION` bumped to `v3-live-events-3` (plus `v3-v2slots-2`/`v3-native-2`,
  which share the lookup) to record the scope change; behavior on evidenced archives is
  unchanged and no pin/substring check breaks (`v3-heave-1` marker untouched). The schema
  inventory script mirrors the gate using its archive year.
- `pilot_parser.py`: the import-time `StatsJumpBall.current_players` assignment is gone.
  `parse_game` patches it scoped (entered first/exited last) and materializes
  period-start jump balls into the BIL `_PeriodStartJumpBall` subclass before exit, so
  `normalize_game`'s post-parse reads keep starters semantics with zero permanent
  pbpstats mutation. Tests prove: no mutation at import (subprocess), materialization
  survives patch exit, class restored on exception, mid-game delegation intact.
- Bronze boundary: kept `BRONZE_START_YEARS` 1996–2002 and documented why (module
  docstring + ADR-0068 addendum): the cutoff is #491 scope (new builds 1996–97..2001–02
  plus swept pre-existing 2001–02/2002–03), not quality - 2003–04's profile is identical;
  2002–03 is dual-regime (bronze both-types vs ADR-0045 regular-only HISTORY_ONLY, which
  bronze eligibility does not override); no `issue-491-rows-v1` for 2002–03 because its
  rows exist under ADR-0045 pins (`issue-162-rows-v1`/`issue-490-rows-v1`).
- Stale refs in the #491/#492 handoff fixed: ADR-0068/0069/0070 (not 0066/0067), PR #503
  (`dc338a5`), merged-CI count 1604 passed/21 skipped (branch-time file counts labeled).

## Key decisions and discoveries

- Explicit pre-parse guard over remain-in-order filtering: the issue's "fail closed"
  intent is only guaranteed deterministically this way; opt-in repair retries operate on
  raw-derived streams and are unaffected in their legitimate rescues.
- Season gate derived from `game_id` (no caller signature changes across the five
  `rebuild_game` wrappers); cutover `< 2018` follows the evidence (pairs occur zero times
  in 2018–19+ archives). Unknown/malformed ids are treated as modern (fail closed).
- Subclass-swap materialization is required for correctness: `normalize_game` reads
  `current_players` after `parse_game`'s patch exits, and the opening tip has no
  `previous_event`; a naïve patch-only move reintroduces the v8 crash/wrong-lineup bugs.
- Freeze audit: `pilot.py`/`pilot_parser.py`/`historical_tier.py` are in no freeze
  manifest; `pilot_v3_events.py` only in historical `xpm-freeze-v1/v2`. Active freezes
  are untouched by this change (BPM v2's single pre-existing `pilot_sources` mismatch is
  #505's scope, PR #510).

## Verification performed

| Check | Actual result |
| --- | --- |
| `ruff check .` / `ruff format --check .` | Pass |
| `mypy src` | Pass (242 files) |
| `pytest -q` (full, local) | Pass — 1638 passed, 4 skipped (reviewer reproduced identical counts) |
| 1996–2000 acceptance audit (reviewer, pinned archives) | Zero non-zero V3-only events; zero acceptance change in range |
| Freeze audit | No active freeze hashes edited pilot files (see above) |
| Independent review (fresh context, exact diff) | APPROVE-WITH-NOTES, no blockers; comment-scoping/boundary-test/stale-string notes applied |
| CI (Draft PR) | Pending at commit time; see PR checks |

## Blockers and remaining risks

- None blocking. Modern-season rebuilds will newly quarantine games with genuine
  V3-only events (intended fail-closed; reviewer sampled 2023–24: 10 games/15 events).
- Quarantined games failing pre-dedup checks no longer carry jumpball/duplicate strata
  (valid games unchanged); downstream strata counts on rebuilds will differ for those
  quarantined games only.

## Next actions

- Maintainer review of the Draft PR. Do not merge without separate authorization (per tasking).
- Coordinate merge order with #505 (PR #510): independent files/freeze surfaces, but both
  touch `docs/DECISIONS.md` (ADR-0071 there vs ADR-0068 addendum here) - trivial textual merge.

## Addendum: adversarial-review (Gemini) fixes — rebase, pulse amendment, guard removal

1. **Rebased onto current `origin/main`** (which merged PRs #504 pulse-freeze-v1, #505,
   #506, #499 after this branch was created). The rebase was clean except the expected
   `DECISIONS.md` adjacency (ADR-0071 from #505, ADR-0072 from #516 and ADR-0073 from #520 now precede the new ADR-0074).
2. **`pulse-freeze-v1` collision resolved by emitting `pulse-freeze-v2` (ADR-0074).**
   PR #504's `pulse-freeze-v1.json` hashes `src/bil/data/pilot_v3_events.py`, which #508
   edits. An earlier in-place amendment of v1 (first Gemini round) was superseded on
   re-review: PR #516's `m11-final-freeze.json` pins v1 at SHA-256 `9498f663...`, so v1 is
   restored byte-identical on disk (historical record) and `pulse-freeze-v2.json` is
   emitted as the mechanical rebind (ADR-0070/0071 pattern): `VERSION`/`FREEZE` repointed
   in `bil.models.pulse.validation`, regenerated via its freeze CLI (diff vs v1 limited to
   `version`, the amendment entry, the `pilot_v3_events.py` + `validation.py` code hashes,
   and the ignored `harness_base_commit`), and `bil.evaluation.m11_final`'s live pointer
   updated to v2 (committed `m11-final-freeze.json` untouched; exports rebind on next
   score, ratings unchanged). Coordination with PR #518 (#498), which also edits
   `pilot_v3_events.py`: this single v2/ADR-0074 is the rebind both land on - #498 appends
   its amendment to v2 (updating that hash) instead of cutting a v3.
3. **Eager `v3_only` raise removed.** The pre-parse guard newly quarantined 9 accepted
   Gold games (2 in 2022-23 `issue-19-v6`, 7 in 2023-24 `issue-52-v1`) that parse cleanly
   in V2 order and pass 26/26 hard checks without invoking V3 order (verified against the
   pinned Gold builds on review). `pilot.py` now keeps only the 0-filter:
   `order = [n for n in reference.order if n != 0 or n in raw]` — non-zero V3-only events
   remain in `order` and fail closed inside the parser whenever V3 order is actually
   invoked (`primary_order` / `_archived_order` coverage checks), preserving 100% Gold
   V2 reproducibility. Tests updated accordingly (42 retained, accepted in V2 order).
