# Daily 2026–27 feed rebuild and strict-rolling EI producer (#675)

**Issue #675 · Parent #668 (lean live set) · Feed `bil.data.live_2027_feed` · Producer `bil.models.ei_2027_live` · Identity ADR-0079**

**Evidence class: Experimental (real-data rehearsal on the Dec-14 capture).** This note records a real rebuild of the 2026–27 feed from the latest `postgame_github` capture and two real strict-rolling EI origins produced from it, plus the governance registration of the lean-set EI identity. The December origins are **reconstructions from a later bulk capture**, not genuine pre-tip receipts (see “Honesty limits”); no enrollment, capture job, or trial scoring is claimed. No existing `src/` module was modified (additive wrappers only); #44/#55 untouched; no EPM output was used anywhere in fitting or selection (PROJECT_PLAN §2).

## What shipped

| Deliverable | Artifact |
| --- | --- |
| Feed rebuild CLI (`rebuild`) | `src/bil/data/live_2027_feed.py` — `build_espn_box_crosswalk` → crosswalk assertion → `build_reconciled_2027_silver` → `load_reconciled_2027_season_load` load check; exclusive-create date-stamped output + `receipt.json` |
| Daily EI producer CLI (`produce`) | `src/bil/models/ei_2027_live.py` — one `refresh_origin(..., mode="strict_rolling")` origin per run, reusing #304’s exact Inputs construction (same frozen config/SPM parent/strict captures via its helpers) without the retrospective rehearsals and drills that make a daily wrapper unsuitable |
| Identity registration | ADR-0079 in `docs/DECISIONS.md` |
| Tests | `tests/test_live_2027_feed.py`, `tests/test_ei_2027_live.py` (synthetic, data-free) |

## Feed rebuild (Experimental, real run)

Command (from the #675 worktree, private store read by absolute path):

```bash
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.data.live_2027_feed rebuild \
  --store "$ROOT/data/raw/local-captures" \
  --output-root "$ROOT/data/processed/2026-27/live-feed-v1"
```

Output: `data/processed/2026-27/live-feed-v1/2026-12-14/` (new directory, exclusive-create; 0.9 MiB). Input manifest SHA-256 `16eeccae…` (capture `20261214T083005Z`, `captured_utc 2026-12-14T08:30:05Z`).

| Count | Value |
| --- | --- |
| Player crosswalk rows (all `match_status=exact`) | **509** |
| Game crosswalk rows | 364 (355 admitted `exact` + 9 non-admitted `missing_bentes`) |
| Reconciled feed / accepted / quarantined games | **355 / 355 / 0** |
| Reconciled rows (possessions) | 70,487 |
| Max game date (reconciled / crosswalk ESPN box) | 2026-12-10 / 2026-12-12 |
| Season-load check | 355 games, 70,487 rows, max 2026-12-10 |

The processed feed previously stopped at 2026-11-30 (303 games); the rebuild extends it through December with zero quarantined games, passing the silver 95% floor at 100% coverage of the 355-game completed denominator. The 9 non-admitted games are the Dec-11/12 ESPN-box games absent from the Bentes objects (`missing_bentes`); they never enter the logs or silver.

**Crosswalk assertion (fail-closed, Original).** After the crosswalk build and before the reconciled build, the wrapper reads the emitted parquets and requires: every `player_crosswalk` row `match_status == "exact"` (the only documented admitted player status), and every *admitted* (`admitted=true`) game row `match_status == "exact"`. Non-admitted game rows are counted in the receipt, not admitted. The manifest’s player status counts must also agree with the parquet. Any violation aborts before `build_reconciled_2027_silver` runs (synthetic-tested).

Output file SHA-256 prefixes (full values in `receipt.json`): `crosswalk/player_game_logs.parquet fc32871f…` (7,843 rows), `crosswalk/player_crosswalk.parquet 59b5c38f…`, `crosswalk/game_crosswalk.parquet cd6d6aad…`, `crosswalk/team_game_logs.parquet 676ab5ff…`, `reconciled/model_row_2026_27_reconciled.parquet 7d88139a…`, `reconciled/game_reconciliation_reconciled.parquet 1c41627b…`.

## Strict-rolling EI producer (Experimental, real runs)

```bash
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.models.ei_2027_live produce \
  --origin 2026-12-08 \
  --raw "$ROOT/data/raw" --processed "$ROOT/data/processed" \
  --feed-dir "$ROOT/data/processed/2026-27/live-feed-v1/2026-12-14" \
  --output-dir "$ROOT/data/processed/2026-27/ei-live-v1/2026-12-08" \
  --rehearsal
```

(and identically for `2026-12-14`). `--rehearsal` was required because the worktree carries the uncommitted #675 files; production mode without it refuses a dirty tree before creating any output (verified live: refusal at HEAD `ba42d2b…`, no output directory created). The producer manifest records git HEAD and cleanliness, and the refresh manifest records its own (`working_tree_clean=false` here, honestly).

**Config digest (Documented mechanism, Experimental confirmation).** Before loading seasons, the producer derives `ei_refresh_config_id` over exactly the `{config, parents, version}` the refresh will write. Both published manifests derive **`d68bcb1c345d…b655`** — the pinned lean-set identity (`EI_REFRESH_CONFIG_ID_PIN`, ADR-0079). The STOP condition (digest drift → report, never edit pins) did not trigger; no pin was edited. The digest is unchanged by the new December inputs because it covers only config+parents+version, not the daily row/box input digests.

| Origin | Artifact | Ratings SHA-256 | Players | Window (rows) | Window last / box last |
| --- | --- | --- | --- | --- | --- |
| 2026-12-08 | `125399ea344bc6f…` | `e85882ae81017f3c…` | 746 | 2024-12-08…2026-12-07 (456,486) | 2026-12-07 / 2026-12-07 |
| 2026-12-14 | `efc844926757b619…` | `c5335df23c7993c9…` | 745 | 2024-12-14…2026-12-10 (455,136) | 2026-12-10 / 2026-12-10 |

**Verification (Experimental, independent reload).** A fresh process loaded both origin directories together through `ei_refresh_adapter([...], expected_config_id=EI_REFRESH_CONFIG_ID_PIN)` and `checked_snapshot(adapter, 2026, D)` for each `D`; both snapshots returned with `as_of == D`, season 2026, 746/745 players. The adapter re-verifies the `ratings.csv` hash against each manifest and `window_last < as_of` (456,486-row window ends 2026-12-07 for the Dec-08 origin).

**Timing/memory (Experimental, `/usr/bin/time -l`, 2 threads).** Feed rebuild: 38.3 s real, 0.34 GiB peak RSS. Each EI origin: 2.6 s / 2.5 s real (producer-internal elapsed 1.984 s / 2.0 s), 1.42 / 1.44 GiB peak RSS — well inside the <240 s / <4 GiB target. These are single-origin warm-cache rehearsal numbers on this host, not a launchd cadence guarantee.

## Honesty limits (load-bearing)

- **Bulk-capture clocks (Documented).** The Dec-14 capture’s observation clock is `2026-12-14T08:30:11Z` (earliest-observed per object; the ESPN objects were first seen in this capture). Both origins’ cutoffs (midnight ET: Dec-08 05:00Z, Dec-14 05:00Z) precede it, so each source resolution records 710 `available_at_or_after_cutoff` exclusions (355 possession + 355 box games). The producer labels these origins `strict_rolling_reconstruction_from_later_bulk_capture`, not genuine post-observation receipts.
- **Earlier-only still holds by game date (Documented).** `prepare` reads only possessions/box appearances dated strictly before the origin (audit: `window_last`/`box_last` < origin above), so the fitted ratings use no same-day or later game, regardless of the bulk clock. What is *not* established is that the data was available before tip on that date — a daily production cadence needs a capture observed before `eastern_origin(D)` (with 08:30Z daily captures, origins become post-observation from the next day), which is an enrollment-cadence decision for #668, not solved here.
- **Production cleanliness (Documented).** The two rehearsal origins carry `working_tree_clean=false` provenance (dirty worktree). Production runs require a clean tree at the committed HEAD; the rehearsal flag exists so rehearsals never masquerade as production receipts.
- **Identity scope (Original, ADR-0079).** `d68bcb1c…` is registered for the lean set only. It is not the ten-arm frozen pin `b3cf2c9c…` (the M9.6 archive-file hash, shared with `darko_dpm`), and this work does not change `m12_qualify` readiness constants or claim ten-arm equivalence.

## Failure modes exercised

Synthetic tests cover: non-`exact` player status and admitted non-`exact` game status aborting before the reconciled build (reconciled builder asserted uncalled); empty player crosswalk; manifest/parquet player- and game-status-count disagreement; exclusive-create refusal (feed and EI outputs, both end-to-end); production-mode dirty-tree refusal before any season load; config-digest drift refusal before loading or output creation, with the STOP/re-registration message; box-log SHA tamper/missing-pin refusal; CLI refusal of `--expected-config-id` and of a missing `--feed-dir`; adapter load of a synthetic origin through `checked_snapshot`; tampered `ratings.csv` and wrong expected config ID rejections. The dirty-tree refusal and both real origins were also exercised on the live tree as described above.

## Review r1 remediation (2026-12-15)

Independent review r1 raised one blocker (B1) and five non-blocking items; all are addressed in the remediation commit:

- **B1 (blocker):** the `produce` CLI no longer accepts `--expected-config-id` (argparse refuses it; covered by test). The CLI always runs under `EI_REFRESH_CONFIG_ID_PIN`; the Python `expected_config_id` parameter remains for synthetic tests/internal callers only. ADR-0079’s re-registration rule is now enforced at the CLI boundary, not just documented.
- **NB1:** the producer re-verifies `player_game_logs.parquet` and `team_game_logs.parquet` SHA-256s against the crosswalk manifest before loading them (tamper/missing-pin tested).
- **NB2:** producer manifests now carry `production_receipt_eligible` and a prominent `receipt_warning`; a reconstruction-class or rehearsal origin is never marked production-receipt eligible, even without `--rehearsal`. (The published Dec-08/Dec-14 rehearsal manifests predate this field but already carry `receipt_class` + `rehearsal=true`.)
- **NB3:** `--feed-dir` (or both explicit feed dirs) is now required; the silent fallback to the stale issue-303/304 feed is removed and CLI-refused.
- **NB4:** the two previously untested paths (EI exclusive-create refusal, manifest/parquet player-count disagreement) now have tests; the failure-modes paragraph above describes the actual coverage.
- **NB5 (cheap tightenings):** empty player crosswalk fails closed; `_collect_output_hashes` requires every manifest record to carry a SHA-256; game status counts are cross-checked against the parquet like player counts.

Real-data revalidation of the remediation (scratch outputs under `bil-m12v2-out/675/recheck/`, published dirs untouched): feed rebuild reproduced all six output hashes bit-identically, and the Dec-08 origin reproduced artifact `125399ea…` / ratings `e85882ae…` exactly, now with `production_receipt_eligible=false` and the reconstruction warning recorded. Targeted tests: 25 passed; `ruff check`, `ruff format --check`, `mypy src` clean. Full suite not rerun (remediation touched only the two new modules, their tests, and docs).

## Reproduction

1. Feed: the `rebuild` command above (requires the private `postgame_github` store; output must be a new directory).
2. Origins: the two `produce` commands above with `--rehearsal` on a dirty tree, or without it on a clean committed tree.
3. Verify: load `ei-live-v1/<D>/<D>/<artifact_id>` pair through `ei_refresh_adapter` + `checked_snapshot` as in the verification paragraph; compare `ei_refresh_config_id` of the manifests against `EI_REFRESH_CONFIG_ID_PIN`.

## Open risks / next steps

- Daily cadence vs cutoff: decide the enrollment origin convention so captures are observed before cutoff (see honesty limits); until then December origins remain reconstructions.
- Bentes lag: reconciled possessions end 2026-12-10 while ESPN box reaches 2026-12-12 (9 games `missing_bentes`); daily rebuilds inherit whatever lag the bulk objects carry — the receipt makes the gap explicit each run.
- Identity drift is fail-closed by design: any config/parents/version change bricks the producer until a new ADR re-registers the digest (ADR-0079) — intended, but maintainers must not “fix” it by editing the pin.
