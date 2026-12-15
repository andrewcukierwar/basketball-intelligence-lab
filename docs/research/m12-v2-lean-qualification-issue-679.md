# M12 v2 lean-control qualification, matched-minutes variant and timed rehearsal (#679)

**Issue #679 · Parent #668 · Module `bil.evaluation.m12_qualify_lean` · Producers #675 (EI) / #676 (darko) / #677 (EPM v2, stable-digest fix merged) · Sealer #678 · Denominator pin `schedule-denominator-v1/2026-12-14`**

Labels: **Documented** = read in code/files or measured this run where stated; **Experimental** = measured this run; **Original** = design introduced here. Evidence class: real 2026–27 producer outputs and the pinned schedule denominator; December origins are retrospective rehearsals on captured feeds, **not** genuine pre-tip enrollment receipts. No existing `src/` file was modified; `m12_qualify` / `m12_live_qualification` are imported unchanged. No EPM output is a target anywhere (PROJECT_PLAN §2); all information is strictly earlier-only by game date.

## Lean identities (fail closed)

| Arm | Registered lean digest | Source | Producer |
|---|---|---|---|
| `ei_daily` | `d68bcb1c…b655` (= `EI_REFRESH_CONFIG_ID_PIN`) | ADR-0079 lean-set registration (#675) | `bil.models.ei_2027_live` |
| `darko_dpm` | `7771916d…9b1` | `darko-live-2027-v1` config digest over frozen box fit/Kalman/temporal/ridges (#676) | `bil.models.darko.live_2027` |
| `epm_v2` | `7b202f49…d5b5` | Stable **method** digest (canonical `config_hash`), identical across origins/rebuilds; per-origin inputs carried separately as `input_digest` (#677 fix `510d302`, merged before this run) | `bil.models.epm.v2_live_2027` |

**Documented:** none of the three equals the frozen ten-arm archive hash `b3cf2c9c…` (the M9.6 archive-*file* hash, shared by the frozen EI/darko pins) — the #638 incommensurability trap is not repeated. Adapters fail closed on any other digest: EI via `ei_refresh_adapter(expected_config_id=<registered>)`, darko via manifest `config_hash` + canonical-parquet metadata, EPM via manifest `method_digest == config_hash == registered` **and** both output-file SHA-256 pins (pre-fix `epm-v2-live-v1` rebuild-specific digests are rejected as unknown lean identities; synthetic-tested).

## What was built

- **`src/bil/evaluation/m12_qualify_lean.py`** (new, additive): per-arm-date adapters (`ei_lean_adapter`, `darko_lean_adapter`, `epm_lean_adapter`) through `checked_snapshot`; projected forecasts through the frozen M11 heads exactly as #638 (`game_raw(view="projected")` + `calibrate`, heads/intercepts from the pin-verified M11 report, pace `EXPECTED_PACE`); matched-minutes variant through #638's `supplied_game_raw` fed by #678 sealed candidate vectors, with consumed-parameter digests (`apply_frozen_heads` heads actually consumed + local snapshot-preprocessing digest; ensemble weights/members labelled `not_checked` with reason, never `None == None`); #638's `minutes_variant_assessment` perturbation proof (supplied≡`game_raw`, 5-minute shift changes every arm, deterministic rerun) reused per date; **independent replay** (`replay_raw_margins`) that fresh-reads the raw CSV/Parquet snapshot files with own arithmetic and must agree **exactly** (bitwise; operation order mirrored from `team_net`/`game_raw` and asserted `derived == writer`).
- **Games/index:** scheduled games from the pinned denominator (`schedule-denominator-v1/2026-12-14/schedule.parquet`, SHA-256 `e4f6a035…` verified against `pin.json`; 1,230 regular-season games in the pin); projected minutes from the shared strictly-earlier `BoxIndex` (2025 logs `issue-133-r3-v1`, 28,572 appearances + 2026 live-feed crosswalk logs, 7,843 appearances).
- **Readiness semantics (Original):** `qualified` = registered identity verified, `checked_snapshot` pass, projected forecasts computed, independent replay exact, no conditions. `conditionally_ready` = pipeline passes with recorded conditions (`producer_reconstruction_from_later_bulk_capture`, `producer_working_tree_not_clean`, `producer_retrospective_origin`, `no_sealed_minutes_vector`, `sealed_minutes_partial_coverage`, …). `blocked_*` = `blocked_identity_unknown_digest` / `blocked_missing_producer` / `blocked_snapshot_clock` / `blocked_forecast` / `blocked_replay_mismatch` / `blocked_no_games_on_day` / `blocked_missing_head`. Arm summary = worst date.
- **`scripts/m12_lean_daily.sh`**: feed rebuild (skipped if feed root already at latest capture date) → EI → darko → EPM → qualify, each step wall-timed, producers exclusive-create with skip-if-published guards, producer failures logged and carried into the evidence as `blocked_*` (qualify still runs), sealed evidence JSON outside the repo. `--run-tag final` finalizes a prior date's matched variant.
- **`scripts/launchd/com.basketball-intelligence-lab.m12-lean-daily.plist.in` + `scripts/install_m12_lean_daily_launchd.sh`** (dry-run default, `--install` snapshots `git archive HEAD` runtime incl. `docs/research` frozen inputs; **not installed** by this issue). Schedule: 04:30 local daily — after the 03:30 postgame capture it consumes, and independent of the #678 sealer's 120 s T−30 cadence; see script/template comments and §Schedule.

## Timed end-to-end rehearsal (Experimental, this host, 2 threads, heavy slot held)

Steps run for origins **2026-12-08** and **2026-12-14** (outputs under `/Volumes/Mini SSD/bil-m12v2-out/679/`):

| Step | Result | Wall | Peak RSS |
|---|---|---|---|
| Feed rebuild | Skipped — `live-feed-v1/2026-12-14` already at latest capture (`20261214T083005Z`, #675) | — | — |
| EI produce | Skipped — `ei-live-v1/<date>` origins already published (#675); adapter re-verified both (745–746 players) | — | — |
| darko produce | Skipped — `darko-live-v1/<date>` origins already published (#676); adapter re-verified both (1,342 players) | — | — |
| EPM produce (fresh, to scratch `epm-v2-live-v2/`) | **2026-12-08 published** (`method_digest == 7b202f49…`, 1,089 players, parquet SHA `b0682c0f…`, heads SHA `113db599…`). Request for **2026-12-14 failed**: `requested origins are not calendar origins` (see Limitations) | 14.98 s | 4,056,891,392 B (**3.78 GiB**) |
| #678 sealer replays (`--now`, `--no-timestamp`) | 13/13 games sealed (Dec-08: 2; Dec-14: 11) in 9 window runs | 1.6–5.9 s/run (~44 s total) | ≤188 MiB/run |
| Qualify CLI (both dates) | Evidence sealed (below) | 1.08 s (`/usr/bin/time`); internal 0.42 s | 191 MiB |
| **Lean pipeline total** (feed skip + reused EI/darko artifacts + EPM produce + qualify) | | **≈16.1 s < 240 s** | **max per-process 3.78 GiB < 4 GiB** |

Grand total including the nine sealer replay runs ≈60 s, still inside 240 s. RSS is per-process (each step its own process); the EPM universe build dominates and varies ±15% run-to-run per #677 — one earlier #677 December attempt tripped its 4 GiB guard, so treat 3.78 GiB as near-cap, not comfortable headroom.

### Readiness records (Experimental)

Evidence JSON: `/Volumes/Mini SSD/bil-m12v2-out/679/evidence-679.json`, file SHA-256 `b661d76c…`, canonical `evidence_sha256 = b4e19f42…` (re-verified via the module `verify` subcommand). Daily-script exercise (2026-12-08, all producer steps skip-guarded): `lean-daily-test/2026-12-08/evidence.json`, SHA-256 `bf6efc2d…`, canonical `d2a5f827…` — same per-arm verdicts for that date.

| Date | Arm | Status | Reasons / conditions | Replay | Matched minutes |
|---|---|---|---|---|---|
| 2026-12-08 (2 games) | darko_dpm | **qualified** | — | exact | computed, 2/2 sealed |
| 2026-12-08 | epm_v2 | **qualified** | — (fresh origin, stable digest) | exact | computed, 2/2 sealed |
| 2026-12-08 | ei_daily | conditionally_ready | `producer_reconstruction_from_later_bulk_capture`, `producer_working_tree_not_clean` | exact | computed, 2/2 sealed |
| 2026-12-14 (11 games) | darko_dpm | **qualified** | — | exact | computed, 11/11 sealed |
| 2026-12-14 | ei_daily | conditionally_ready | same EI provenance conditions | exact | computed, 11/11 sealed |
| 2026-12-14 | epm_v2 | **blocked_missing_producer** | no 2026-12-14 calendar origin in the #677 producer on the Dec-14-capture feed | — | — |

Arm summary: `darko_dpm` qualified; `ei_daily` conditionally_ready (identity ADR-0079 lifts the #638 identity block; only #675 reconstruction provenance conditions remain); `epm_v2` blocked_missing_producer **on 2026-12-14 only** (qualified on 2026-12-08). Projected minutes coverage (rated share) 1.0 and cold share 0.0 on both dates for all arms (mid-season, all projected players rated — a sample property, not a cold-player proof). Minutes-variant proof per date: supplied baseline reproduces `game_raw` (max diff 0.0), 5-minute perturbation changes every arm, reruns deterministic, consumed heads/preprocessing verified identical.

Supporting probe (Experimental): published `epm-v2-live-v2` origins 2026-11-15 / 2026-11-30 / 2026-12-10 all load through `epm_lean_adapter` + `checked_snapshot` under the same registered digest with **different** `input_digest_sha256` values (Nov vs Dec feeds) — the stable-method/per-origin-input split works as designed.

## Limitations and open risks (load-bearing)

1. **EPM calendar-origin constraint (Documented behavior, Experimental failure).** The #677 producer only publishes origins that are calendar dates present in its feed data. On the Dec-14-capture feed (reconciled rows through 2026-12-10) there is no 2026-12-14 origin, and on a genuine morning-of feed (data through D−1) origin D itself would not be a calendar date. As built, EPM origins become producible only retrospectively, after that date's games enter a capture. Pre-tip live EPM snapshots for date D need a producer change (extend the calendar to the next date; #677/#680 follow-up) — this issue is additive-only and does not make it. Enrollment design must not assume same-morning EPM availability.
2. **EI reconstruction provenance (Documented, #675).** The December EI origins were built from a bulk capture observed after their midnight-ET cutoffs (`strict_rolling_reconstruction_from_later_bulk_capture`, dirty-tree rehearsal manifests). They qualify the *pipeline and identity*, not genuine pre-tip receipts; a live cadence needs captures observed before cutoff (enrollment decision, #668/#680).
3. **Matched-minutes coverage in live mornings (Inferred).** The rehearsal sealed all 13 vectors by replaying the sealer at each tip window. A genuine 04:30 run precedes every T−30 freeze that day, so the matched variant will record `no_sealed_minutes_vector`/`sealed_minutes_partial_coverage` (conditionally_ready) until the next-day `--run-tag final` qualification. The sealer itself must be installed and running for any vector to exist live (#678 installer is dry-run by default).
4. **EPM RSS near cap (Experimental).** 3.78 GiB peak on the fresh produce; #677 recorded 3.23–3.98 GiB across runs and one aborted attempt over 4 GiB. Daily runs on a busier machine may trip the producer's guard — fail-closed, but an availability risk for the EPM arm.
5. **Feed lag (Documented, #675).** Reconciled possessions end 2026-12-10 while the ESPN box reaches 2026-12-12 (9 `missing_bentes` games); origins after 2026-12-10 fit through 2026-12-10. Freshness lag is recorded per attempt (0 days here because origins equal game dates; fit-through dates are in the evidence provenance).

## Schedule summary (Documented templates)

- **03:30 local** `capture-postgame-live` (existing): nightly `postgame_github` capture.
- **04:30 local** `m12-lean-daily` (new template, not installed): feed rebuild from that capture → EI/darko/EPM origins for today → qualify projected control for today's schedule. Matched variant pending until vectors seal.
- **Every 120 s** `#678 availability-170-daily` (existing template): seals T−30 candidate minutes per game (freeze ≤ T−25). Lean matched variant consumes these; finalize yesterday via `m12_lean_daily.sh --date <D> --run-tag final --sealed-root <sealer output>`.
- No launchd job was installed by this issue; installation is a maintainer action (`scripts/install_m12_lean_daily_launchd.sh --install`, dry-run verified this run including the no-sealed-root render variant).

## Review r1 remediation (2026-12-15)

Independent review r1 returned BLOCKERS B1–B4; all are fixed in the remediation commit (plus cheap NB2/NB3/NB4/NB5 items). The #677 feed-independent scheduled-origin fix was also merged (`6b24f71` → merge `9ea9989`), which **changes the EPM lean identity**: stable method digest is now `17443834…` (commits to producer module SHA-256 `b94c4e75…`; recomputation verified against the published `epm-v2-live-v3` manifests), and the CLI default EPM root is `epm-v2-live-v3`. The r0 evidence above (`b4e19f42…`, digest `7b202f49…`, EPM calendar block) is superseded by the r1 rerun below; r0 artifacts are retained under `bil-m12v2-out/679/` as history.

- **B1 (seal integrity):** `load_sealed_minutes` now recomputes each payload SHA-256 and checks it against the #678 `funnel.json` pin when present; when `receipt.json`/`forecast.tsr` exist it verifies the sidecar pin and the RFC 3161 chain offline (`verify_sealed_receipt`) including the signed-time window `[frozen, frozen+24h]`. Partial/mismatched artifacts are malformed. Unsigned `--no-timestamp` vectors load only as labelled `unverified_replay_no_receipt` and downgrade every consuming arm (`sealed_minutes_unverified_receipt` → never unconditioned `qualified`). Origin is bound to the game: ET date must equal the game day, and with schedule tips supplied origin must equal tip−30 min exactly. Candidate players must be a subset of the sealed baseline players. Regressions: synthetic tamper/window/origin/subset/receipt tests + a real-artifact A8 check (tampered copy of the Dec-08 sealed dir → `sealed_malformed` via funnel pin, sibling game unaffected).
- **B2 (proof gating):** the per-date minutes-variant proof now gates readiness via `_proof_gate`: raised/missing proof → `minutes_variant_proof_unavailable` condition; supplied≠`game_raw` for the arm → `blocked_forecast`; not-changed/nondeterministic/consumed-mismatch → recorded conditions. Regression test monkeypatches the assessment to raise and asserts no arm stays `qualified`.
- **B3 (per-game malformation):** any malformed sealed file is recorded per game (`sealed_malformed` + error, condition `sealed_vector_malformed`) and the run still seals evidence. Regression test: late-window fixture end-to-end (evidence written, arms `conditionally_ready`).
- **B4 (EPM provenance):** EPM provenance now copies `git`/`module_sha256` (fail-closed vs the registered module SHA when recorded; the method digest itself commits to the module SHA) plus `scored_rows`/`staleness_days`/`feed_max_date`/`scheduled_games`. Absent tree-state evidence → `producer_provenance_absent`; `scored_rows == 0` → `producer_zero_scored_rows`; `staleness_days > 1` → `producer_feed_stale`. NB3: pin/count mismatches now map to `blocked_identity_unknown_digest`. NB2: EI pin injection refused without explicit `synthetic_pin_ok`. NB4: CLI auto-discovers sibling `pin.json`. NB5: darko `players` count now required.
- **NB6:** the r0 ≈16.1 s lean total excluded the failed combined EPM produce attempt; r1 timings below include all attempts.

**r1 rerun (Experimental):** fresh EPM origins produced with the calendar-fix producer to scratch `679-r1/epm-v2-live-v3/` — combined two-origin attempt tripped the producer 4 GiB guard at 16.19 s (no output, known variance); separate retries published 2026-12-08 (16.86 s, 3.63 GiB, scored 393, staleness −2) and 2026-12-14 (16.48 s, 3.63 GiB, **scored_rows 0, staleness 4**, players 1089) under digest `17443834…`. Qualify rerun (evidence `/Volumes/Mini SSD/bil-m12v2-out/679-r1/evidence-679-r1.json`, canonical `cd1e924e…`, file SHA `40551643…`, 1.43 s / 191 MiB): **all three arms `conditionally_ready` on both dates** — replay exact and matched vectors computed everywhere, but the rehearsal sealed vectors are unsigned replays (`unverified_replay_no_receipt`, funnel pins verified), EPM carries `producer_provenance_absent` (no git state in #677 manifests) and on 2026-12-14 additionally `producer_zero_scored_rows` + `producer_feed_stale`; EI keeps its reconstruction conditions. No arm is `qualified` on retrospective replay evidence — by design after B1/B4.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
OUT="/Volumes/Mini SSD/bil-m12v2-out/679"   # SSD scratch, exclusive-create
# EPM origins for the rehearsal dates (fresh scratch root):
OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2 \
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.models.epm.v2_live_2027 \
  --data "$ROOT/data" --season 2026 --origin 2026-12-08 \
  --reconciled-dir "$ROOT/data/processed/2026-27/live-feed-v1/2026-12-14/reconciled" \
  --box-dir "$ROOT/data/processed/2026-27/live-feed-v1/2026-12-14/crosswalk" \
  --output-root "$OUT/epm-v2-live-v3"
# Qualify (sealed vectors from #678 replays under $OUT/sealed):
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.evaluation.m12_qualify_lean qualify \
  --data-root "$ROOT/data" --epm-root "$OUT/epm-v2-live-v3" \
  --crosswalk-dir "$ROOT/data/processed/2026-27/live-feed-v1/2026-12-14/crosswalk" \
  --schedule "$ROOT/data/processed/2026-27/schedule-denominator-v1/2026-12-14/schedule.parquet" \
  --schedule-pin "$ROOT/data/processed/2026-27/schedule-denominator-v1/2026-12-14/pin.json" \
  --sealed-root "$OUT/sealed" --dates 2026-12-08,2026-12-14 \
  --output "$OUT/evidence-679.json"
# Or the whole daily pipeline for one date:
bash scripts/m12_lean_daily.sh --date 2026-12-08 --data-root "$ROOT/data" \
  --sealed-root "$OUT/sealed" --output-root "$OUT/lean-daily"
```

## #697 update (2026-12-15, ADR-0081) — v4 EPM identity + runtime-archive provenance

The EPM lean identity is now the #697 digest `20ff3594…` (module SHA
`6ee20f96…`), superseding `17443834…` for the 2026-27 trial; the CLI and
daily-script default EPM root is `epm-v2-live-v4`. The qualifier accepts
`runtime-archive` tree state as clean provenance for EPM (producer-recorded
`{"commit", "clean": true, "source": "runtime-archive"}`) and for darko via
an explicit qualifier-side basis (darko manifest `clean=false` with no head +
`REVISION` in the qualifier runtime with no `.git` + darko module SHA-256
matching the registered `3be363fb…` pin; the darko producer and its
`7771916d…` digest are unchanged). A dirty real git tree still flags
`producer_working_tree_not_clean` on both arms, and absent tree state still
flags `producer_provenance_absent`. Verified against the published v4
manifests with zero provenance conditions.
