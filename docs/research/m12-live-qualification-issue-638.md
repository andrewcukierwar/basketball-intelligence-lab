# Live-production qualification of the ten-arm reference and its minutes variant (#638)

**Issue #638 · Parent #635 (R4 P0 C) · Runner `bil.evaluation.m12_live_qualification` · Starts from #541 ([m12-prospective-qualification.md](m12-prospective-qualification.md)) · Delivery machinery #540/#618 · Contract [m12-contract.md](m12-contract.md)**

**Evidence class: archived/synthetic rehearsal only — not live readiness (stop rule).** This note extends the #541 inventory (imported, not copied), tests EI configuration equivalence first, attempts bounded clean-build plus next-day adapter-load proof per arm through `checked_snapshot`, exercises the minutes variant with an explicit supplied vector and a 5-minute perturbation, re-derives keys/budgets/raw margins in an independent grader, and times a cold archived load plus the #540 15-game simultaneous-tip battery. It runs no capture, no enrollment, no collector or producer-refit changes, and modifies no frozen reference (#536/#540/#541 code read/imported only).

## Headline verdict

| Claim | Verdict |
| --- | --- |
| Full ten-arm reference (`m12-reference-v1`) qualified for live production | **No.** 0/10 qualified. |
| Minutes variant (same reference, supplied minutes vector) | **Wiring proven offline** (all arms consume the supplied vector deterministically; heads/weights identical), but the live claim is blocked by the same missing producers/identity as the original reference. |
| `ei_daily` | **Blocked (identity)** for the frozen-pin claim; `conditional_diagnostic_only` as the separately labelled #541 reduced diagnostic. Method-config fields match; the identity digests are incommensurable (below). |
| Other nine arms | **Blocked (missing producer)** — no 2026-27 producer/writer bound to the frozen config. |
| Rights / timing blocks | None recorded as the binding block: no arm's rights posture forbids private local production outright (nine are *unassessed* until inputs are pinned), and the rehearsal timings are inside budget — but those timings are archived/synthetic and cannot establish live readiness. |

Evidence JSON (repair rerun, sealed, timing-inclusive): SHA-256 `37dfcca18e1010ac4a8a350e2f9797cfca59e77910010d918ad26ef72d0536ae`. Repair diff vs the PR #650 evidence is limited to the B1/B2/NB fields below (consumed-parameter digests replacing before/after hashes, independent-pin flag, next-day relabel, EI parity/version sourcing, battery notes); verdicts (0/10) and inventory are unchanged, while measured timing floats vary run-to-run (cold 5.45 s, seal battery 3.80 s, RSS 1.02 GiB this run).

## STEP-0: deltas vs the #541 inventory

#541's `ARM_INVENTORY` records are embedded **verbatim** in each #638 row (test-asserted field-for-field); nothing was copied with divergent values and no #541 field was dropped or changed. Added per arm:

- `source_rights`: ADR-0051 posture per source kind. Historical arms: local private archive, no redistribution; live admission requires primary sources (NBA CDN liveData / SportsDataverse V3 + GameRotation) passing all 26 checks — `permitted_live_private=null` (unassessed, no feed wired). `ei_daily` 2026 feed: `silver_preliminary` (Bentes possessions + ESPN private corroborator, no redistribution, primary 26-check admission incomplete) — permitted for private local production, **not** admitted gold/silver.
- `as_of_availability`: snapshot clock (from #541), coverage-end season and as-of max from a fresh read-only probe, `live_2026_coverage` flag (EI only).
- `config_identity`: frozen config hash vs live digest. EI: live refresh digest `d68bcb1c…` (`EI_REFRESH_CONFIG_ID_PIN` from #541, recomputed from the real manifests) vs frozen pin `b3cf2c9c…` — not equal. Nine arms: `live_config_digest=null`, `no_live_identity`.
- `expected_latency_memory`: measured where a path ran (archived-replay attempt walls, adapter loading excluded; process-cumulative peak RSS — see attempts), otherwise explicit `unknown` with nulls. Never fabricated.
- `parity_gaps`: export format (canonical parquet / rating cache / openrapm partitions vs absent live writer), VARCHAR→int identity crosswalk (all arms except EI, whose #304 ratings already carry int IDs), season coverage ending 2025, missing live writer.
- `producer_blocker`: owner producer module + concrete missing piece + next step (table below).

Coverage probe reproduced #541 exactly: every archived export ends at season 2025 (as-of max 2026-04-12 except epm_v2 2026-07-01, openrapm 2026-06-13, arc 2026-06-13 — all still season 2025); EI alone has live 2026 rows.

## EI configuration equivalence (tested first)

Frozen payload is read from the #36 addendum the M9.6 replay itself used (`bil.models.expected_impact_outer` config: `models.ei`, `spm_fit_sha256`), plus `SPM_MANIFEST`; the frozen `spm_origin` and version label are **read from the M9.6 archive file** (`protocol.final_target_origin`, top-level `version`) whose SHA-256 is verified against the frozen pin before use — no hard-coded literals (a changed archive value changes the verdict input; covered by test). Refresh payload is flattened from both real #304 rehearsal manifests (2026-11-15 `b5283bb2…`, 2026-12-01 `347b5997…`; manifests agree on every flattened field). Refresh config ID recomputed via #541's `ei_refresh_config_id` = `d68bcb1c345d…` (matches the #541 pin).

| Field | Frozen | Refresh (2026) | Status |
| --- | --- | --- | --- |
| `window` | `W2` | `W2` | match |
| `offense_ridge` | 8000.0 | 8000.0 | match |
| `defense_ridge` | 8000.0 | 8000.0 | match |
| `spm_fit_sha256` | `1025774a…dd90` | `1025774a…dd90` | match |
| `spm_origin` | `contiguous@2023-06-13` | `contiguous@2023-06-13` | match |
| `spm_manifest_sha256` | `376d89ce…96786d` | `376d89ce…96786d` | match |
| `addendum_sha256` | `1076ab0b…7c` | `1076ab0b…7c` | match |
| `version` | `m9.6-archive:m9-darko-dpm-validation-v2` (archive `version`, read from file) | `origin-refresh-issue-145-v4` | mismatch (provenance) |
| `config_identity_digest` | `b3cf2c9c…` (frozen pin) | `d68bcb1c…` (refresh digest) | **incommensurable** |

**Verdict: `method_fields_match_identity_not_equivalent`.** The frozen pin `b3cf2c9c…` is the SHA-256 of the M9.6 archive *file* `darko/m9_dpm_validation_v2.json`, shared verbatim with `darko_dpm` — it is not a digest of the EI payload at all, and it lives in a different hash domain from the refresh digest of manifest config+parents+version. Field matches therefore cannot establish identity: no mapping from `d68bcb1c…` to the frozen `ei_daily` arm exists in code/data, and inventing one would alias EI to DARKO's archive hash. `can_enroll_as_frozen_pin_arm=false` (synthetic equivalent/unequivalent fixtures cover both branches in tests). EI remains the #541 conditional diagnostic; its `mode=retrospective` / `working_tree_clean=false` provenance from #304 is unchanged.

**Single archived day (2026-11-15) through frozen heads:** adapter built from the archived #304 origins, rehearsed through the frozen projected head — success, 9 games, cold share 0.0, minutes coverage 1.0, freshness lag 0, config `d68bcb1c…`. All five fields **match the #541 rehearsal record exactly**. Next-origin snapshot 2026-12-01 also loads through `checked_snapshot`, but that day has no games in the preliminary box crosswalk (through 2026-11-30), so its game attempt fails `no_games_on_day` — recorded, not hidden.

## Per-arm offline proof attempts (bounded)

Clean build = adapters freshly built from the archived exports in-process (season 2025), then `checked_snapshot` + `game_raw(view="projected")` on sampled day 1; next-day record = the same read-only adapters queried on sampled day 2 (**adapter-load evidence only**: no state carried, no refit, no clean-vs-incremental same-day comparison, and not a readiness gate — verdicts rest on producer/identity blocks reached earlier). This proves the *loader/replay* path end-to-end; it is **not** a producer refit from possessions (see limitations). EI instead uses its real #304 adapter path.

| Arm | Clean day (2025-12-01*) | Next-day adapter load (2026-03-18*) | Cold / coverage | 2026 producer refit |
| --- | --- | --- | --- | --- |
| epm_v2 | success | success | 0.0 / 1.0 | blocked — missing producer |
| ei_daily | success (2026-11-15, 9 games) | snapshot success 2026-12-01; games none that day | 0.0 / 1.0 | exists (#304 archived origins reused; no refit run here) |
| darko_dpm | success | success | 0.0 / 1.0 | blocked — missing producer |
| lebron | success | success | 0.0 / 1.0 | blocked — missing producer |
| openrapm | success | success | 0.0 / 1.0 | blocked — missing producer |
| pipm_classic | success | success | 0.0 / 1.0 | blocked — missing producer |
| bpm_bpm2 | success | success | 0.0 / 1.0 | blocked — missing producer |
| xpm | success | success | 0.0 / 1.0 | blocked — missing producer |
| current_pulse | success | success | 0.0 / 1.0 | blocked — missing producer |
| arc | success | success | 0.0 / 1.0 | blocked — missing producer |

\* Season-2025 sampled game-days (deterministic quantiles, `per_season=2`); as-of is the game date, lag 0. Zeros are a mid-season-sample property, as in #541 — not a proof cold players never occur. Replay attempt walls (excl. adapter loading) are ~0.001 s/arm; process-cumulative peak RSS at attempts ~950 MiB (dominated by archive loading, not per-arm allocations).

### Blockers and owners (nine missing producers + EI identity)

| Arm | Owner (producer module) | Concrete missing piece |
| --- | --- | --- |
| epm_v2 | `bil.models.epm.v2_validate` | 2026 SeasonUniverse inputs from reconciled modern rows + canonical-parquet writer under frozen config. |
| ei_daily | `bil.models.ei_2027_silver_refresh` (+ adapter in `m12_qualify`) | Explicit identity mapping/new freeze binding refresh digest `d68bcb1c…` to the frozen arm; strict-rolling clean-tree origins; 2026 season pin in canonical loader. |
| darko_dpm | `bil.models.darko.validation` | 2026 pinned rows/box-skill inputs + M9.6-style cache builder for modern feed. |
| lebron | `bil.models.lebron.validation` | 2026 luck/box-prior pins + rating-cache builder. |
| openrapm | `bil.models.openrapm.reference` | 2026 season partition: upstream prior parent + daily cutoff refits on modern rows. |
| pipm_classic | `bil.models.pipm.rating` | 2026 canonical stint/box inputs + frozen-config rating run (freeze historical, ADR-0058). |
| bpm_bpm2 | `bil.models.bpm.rating` | 2026 canonical inputs for the rating pipeline. |
| xpm | `bil.models.xpm.rolling` | 2026 dated parents (box priors, RAPM prior, stack features); freeze historical at HEAD (ADR-0063/0071). |
| current_pulse | `bil.models.pulse.rolling` | 2026 box/shot rolling inputs + explicit v1-export vs v2-rebind decision (ADR-0074). |
| arc | `bil.models.arc_loki.validation` | 2026 EBV/action-EV prior inputs + canonical writer; freeze replays only at pinned commit. |

Every non-EI producer additionally needs the VARCHAR→int crosswalk transform in its loader (modern feed supplies VARCHAR `nba_player_id` issue-303 crosswalk; frozen exports use int IDs).

## Minutes variant

Frozen `game_raw` has no supplied-minutes parameter (it projects internally), so the harness replicates its arithmetic exactly with an explicit vector and asserts equivalence when the supplied vector *is* the projection. On archived day 2025-12-01 (first game `0022500309`), shifting **5.0 minutes** from donor `1629130` to recipient `1630595` (home team):

- supplied baseline reproduces `game_raw` for all ten arms (max abs diff 0.0);
- every arm's raw margin changes (first-game change +0.16 to +0.78 raw points by arm; other games unchanged, as expected);
- rerun is deterministic for all arms;
- consumed-parameter digests identical across controls — now a real check, not a re-hash: both controls are routed through the head-applied path (`game_raw`/supplied raws → frozen `calibrate`, plus `ensemble_prediction` with frozen game weights/members for the ten-arm run, exactly as `q.rehearse` does), and digests are captured from the parameters each routing *actually consumed* (per-arm heads, game weights, members, snapshot preprocessing config/cold/clock). Historical run: all four checks `verified_equal`. EI single-arm run: heads/preprocessing `verified_equal`; weights/members labelled `not_checked` with reason "single-arm EI diagnostic: ten-arm ensemble weights/members not applicable (nine members absent)" — never `None == None`. Mutation fixture in tests: routing through tampered heads or swapped members flips the corresponding consumed digest to `mismatch` and fails the comparison.

The same check on EI's 2026-11-15 day (game `0022600236`, donor `1630178` → recipient `1627759`) also reproduces and changes. The variant is thus wired correctly offline; live qualification still requires the ten live producers above for both controls (roadmap §delivery-and-data: both arms sealed from the same upstream evidence).

## Independent grader

`independent_grader` is coded from raw snapshot arrays + supplied minutes only (fresh dict joins, cold fallback from snapshot fields, its own SHA-256 canonical encoding) — it calls none of `supplied_game_raw`/`team_net`/`records_digest`/delivery helpers. On the archived day it re-derived all ten arms' raw margins from the snapshots+minutes: **pass**, max abs diff ≤ 4.9e-15, no 240-minute budget violations, keys exact. The real supplied-minutes writer emits no input IDs, so none were compared in the real run (`writer_input_ids_supplied=false`, recorded — never manufactured by the grader). For the #540 delivery pins, the grader-side `independent_input_pin` reimplements `m12_delivery.input_pin` from raw snapshot/forecast inputs (fresh recursive JSON conversion, UTC clock stamping, canonical SHA-256; no writer-helper import) and **matches the writer pin for all 15 slate games** in tests; the delivery battery itself now uses the independent pin for its evidence. Tampered raw margins and tampered team-minute budgets fail the grader in tests (two tamperings, plus the pin-match check above).

## Timing battery (rehearsal-labelled, NOT live readiness)

| Case | Measured | Budget | Within |
| --- | --- | --- | --- |
| Cold archive load → sealed attempt batch (probe + adapters + 2-day ten-arm attempt + EI 2026 + minutes/grader, from harness entry; excl. interpreter/import) | 5.45 s | ≤120 s | yes |
| #540 simultaneous-tip battery, 15 games (total wall incl. evidence rebuild + grading passes; includes a deliberate ~1.97 s pre-slate sleep until the slate origin — idle wait that **overstates** seal latency, so this component's within-budget reading is conservative) | 3.80 s (last ack ≈2.64 s) | ≤240 s (+60 s slack → 300 s hard) | yes |
| Process-cumulative peak RSS (self+children rusage) | ≈1043 MiB = 1.02 GiB | ≤4 GiB aggregate | yes |

Failure cases through `read_delivery` on the synthetic slate (clean slate admits 15/15):

| Case | Disposition exercised | Result |
| --- | --- | --- |
| revision (invalid correction schedule; invalid-only here — valid-correction admission is exercised by the deterministic test in `test_m12_live_qualification.py` through #540 submit/recover, not re-run with real clocks) | `invalid_correction` ×1 | 14 admitted |
| restart (identical resubmit + recover by slot) | receipt byte-identical, recovery equal | pass |
| lost receipt (caller copy of sealed bytes dropped; witness slot remains) | `missing` ×1, then `recover()` by slot returns byte-identical receipt | 14 admitted, then 15/15 after recovery |
| earlier tip (actual tip at origin, before freeze) | `not_before_tip` ×1 | 14 admitted |
| duplicate (two deliveries, one slot) | `duplicate` ×1 | 14 admitted |
| missing (no delivery) | `missing` ×1 | 14 admitted |

Every expected game is accounted in each pass; a failure counts against coverage, never shrinks the denominator (inherited #540 semantics, unchanged).

**Stop-rule reading:** these numbers bound the *archived loader + synthetic delivery* cost on this host. No live producer refit was timed (none exists for nine arms; EI refit origins are archived #304 outputs reused through the adapter), so cold-refresh/refit latency and memory for live production remain **unknown**, and synthetic results cannot establish live readiness regardless of the margins above.

## Overall verdict

- `qualified`: none. `blocked_identity`: ei_daily (diagnostic conditional only). `blocked_missing_producer`: the other nine. `blocked_rights` / `blocked_timing`: none as binding category (rights unassessed-pending-inputs for nine; rehearsal timings inside budget but not live evidence).
- **Full-reference claim: not qualified.** The minutes variant inherits the same blocks for both controls. Reduced references stay diagnostic (#541 naming/disclaimer unchanged).
- Next unblocking work is per-arm producer construction in the owner modules above (2026 inputs/parents/writers + VARCHAR→int crosswalk), an explicit EI identity decision, and only then a timed live-path rehearsal with strict-rolling receipts — each a separately authorized issue; #638 changes no collector, freeze, or enrollment.

## Limitations and deviations

- "Clean build" here means a fresh in-process adapter build from archived exports + `checked_snapshot` proof, per the bounded design; historical *refit* validation modules were not re-run as live producers (that would measure historical refits, not 2026 production, and several need season pins that do not exist for 2026).
- EI next-day proof is snapshot-load only for 2026-12-01 (snapshot loads; game attempt fails `no_games_on_day` — no games exist that day in preliminary silver) and is recorded as load evidence, not an incremental producer proof or a gate. The historical second sampled day is likewise read-only adapter load.
- Cold timing starts at harness entry (excludes interpreter/import) and measures archive loading, not source capture or refitting; RSS is process-cumulative rusage peak, not sampled aggregate live memory.
- Rights for the nine unwired arms are recorded as unassessed (`null`), not as permitted or forbidden; EI's `silver_preliminary` tier is private-local only and not gold/silver admission.
- **Independent time evidence (AC3) is unmet:** all timings here are local `perf_counter` plus the #540 witness's own seen-clocks on this host. No external/independent clock, remote witness service, or independently observed timestamps were used; live timing qualification still requires that evidence.
- EI parity gaps now record the live #304 `ratings.csv` writer as existing (format/identity differ from the frozen rating cache) with 2026 origins present — the earlier "live writer absent / no season-2026 rows" text for EI was wrong and is corrected in the inventory.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.evaluation.m12_live_qualification \
  --data "$ROOT/data" \
  --output /tmp/m12-638-evidence.json
```

Output must not already exist and must be outside the repository (refuse-overwrite, exclusive-create, digest-sealed; `read_evidence` verifies). `--skip-rehearsal` limits the run to inventory + EI equivalence; `--skip-delivery` skips the #540 synthetic battery. Data tree and archived files are read only.
