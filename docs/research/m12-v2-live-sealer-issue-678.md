# M12 v2 live sealer (#678): #170 daily sealed forecasts, RFC 3161 receipts, launchd job

**Issue:** #678 (parent #668; forecast primitive #170; timestamp profiles vendored
from the private #44 shadow runtime, which is read-only and untouched).
**Status:** Implemented and rehearsed on real data; **not installed** (the lead
installs after review). Claims are labeled Documented / Inferred / Experimental /
Original per `docs/PROJECT_PLAN.md` §2. No EPM outputs are used anywhere; every
origin consumes strictly earlier-only information.

## 1. What was built (Original engineering)

| File | Purpose |
|---|---|
| `src/bil/models/availability_170_daily.py` | Daily sealer CLI `run` / `verify` |
| `src/bil/evaluation/rfc3161_receipts.py` | RFC 3161 timestamping, vendored #44 profiles |
| `src/bil/evaluation/tsa_certs/*.pem` | Vendored pinned trust material (package data) |
| `scripts/launchd/com.basketball-intelligence-lab.availability-170-daily.plist.in` | launchd template, `StartInterval 300` |
| `scripts/install_availability_170_launchd.sh` | Renderer/installer, dry-run by default |
| `tests/test_availability_170_daily.py`, `tests/test_rfc3161_receipts.py` | Synthetic tests (19) |

All additive: no existing `src/` file was modified; `#44` runtime/plist/protocol
and the `#55` availability job/data are read-only inputs.

CLI (task contract):

```
python -m bil.models.availability_170_daily run \
  --availability-root <availability-55> --store <local-captures> \
  --output-root <outside-repo> [--now <ISO8601 with tz>] \
  [--ei-ratings <ratings.csv>] [--bill-mill-dir ...] [--box-prev-dir ...] \
  [--box-dir ...] [--season YYYY] [--no-timestamp] [--certs ...] [--openssl ...]
python -m bil.models.availability_170_daily verify --output-root ... [--date ...]
```

## 2. Canonical parents for live use (Documented)

* **Games/reports:** `load_availability_day_games(availability_root, day)` — the
  #55 schedule snapshot + verified report parents, exactly as `run_benchmark`.
* **Roster:** Bill Mill daily snapshot for the game date built by
  `build_snapshot_from_bill_mill` with the ADR-0051 alias ledger, plus
  `NBA_Player_Movement` events from `--store` (`load_local_capture_movements`,
  since Oct 1 of the season), resolved by `pragmatic_roster_at` at the origin.
  The daily CLI loads only the needed day's snapshot (same manifest/clock logic
  as `load_bill_mill_day_snapshots`, which `run_benchmark` uses for its fixed
  4-day cohort) — loading every historical day every 5 minutes would not scale.
* **Box:** `box_at(captures, origin)` over captures built exactly as
  `run_benchmark` (`load_appearances` for the 2025 + 2026 dirs,
  `build_box_captures_from_logs`, next-morning 08:00 UTC availability clocks).
* **Frozen EI ratings (the #170 benchmark parent):** the 2026-11-15 #304
  artifact `b5283bb279152a15ec90f627947ab194734ac9687aca57e8d6ff592500cbe36b/ratings.csv`
  (Documented: `availability-minutes-benchmark-170.md:10` — “identical frozen
  2026-11-15 EI ratings … strictly predating the Nov 27–30 cohort”). A later
  2026-12-01 origin (`347b5997…`) also exists on disk, but it is **not** the
  #170 benchmark snapshot; the minutes forecast itself does not consume EI
  ratings at all (EI + frozen #39 pace/calibration enter only the benchmark's
  matched-outcome scoring). The sealer therefore accepts `--ei-ratings`: when
  given, the snapshot is loaded with `load_frozen_ei_snapshot`, hashed, recorded
  in the funnel (`path`, SHA-256, `as_of`, snapshot id), and a game is sealed
  only if `as_of` strictly predates the origin date; when omitted the funnel
  records `ei_ratings: null` and minutes forecasts seal without the matched-EI
  provenance claim. The installer defaults `--ei-ratings` to the canonical
  Nov-15 artifact above.

## 3. Clock contract and funnel (Documented primitives, Original wrapper)

Origin = scheduled tip − 30 min; freeze deadline = origin + 5 min (tip − 25),
the registered clocks enforced inside `forecast_minutes`/`freeze_forecast`
(`availability_minutes.py`). The sealer preloads games/parents/roster/box/EI
first (measured ~3.5 s total on the rehearsal below), then decides per game:

| Status | Meaning |
|---|---|
| `sealed` | Built and frozen inside `[origin, origin+5min]` this run |
| `already_sealed` | `forecast.json` exists (idempotent rerun; bytes never rewritten) |
| `pending_future_origin` | `now < origin` |
| `missed_origin` | `now > origin+5min` (or inputs consumed the window) — **never sealed late** |
| `late_schedule` | `schedule_available_at > origin` (benchmark parity) |
| `no_roster_snapshot` | No Bill Mill snapshot for the date |
| `ei_not_predating_origin` | Pinned EI `as_of` not strictly before the origin |
| `error` | Forecast construction raised `ValueError` (reason recorded) |

Per-day funnel: `<output-root>/<YYYY-MM-DD>/funnel.json` (Eastern date of the
run instant), merged across the day's 5-minute runs (latest per-game record,
run history, counts, provenance incl. EI pin and input roots). Sealed forecast
directories are exclusive-create via `freeze_forecast`; only the funnel log is
updated in place (atomic replace) — it is a log, not a sealed artifact. Output
roots inside the repository are refused. `--now` is a rehearsal clock: with it,
`generated_at`/`frozen_at` equal the fixed instant (deterministic replay);
without it, per-game wall-clock instants are used and re-checked against the
window before freezing.

## 4. RFC 3161 receipts (Documented profiles, vendored verbatim)

`bil.evaluation.rfc3161_receipts` is copied from the private #44 file
`box-shadow-44/runtime/src/bil/shadow_receipt.py` (read-only; SHA-256
`4494dfc48a431ee10e5eff03c05627dc56e32eef80e75920f50b686d09f43727` at read time,
2026-12-15). Copied verbatim: the ordered profiles freetsa
(`https://freetsa.org/tsr`, file-SHA pins `2151b611…`/`8bfb0305…`), Sectigo
(`https://timestamp.sectigo.com`, USERTrust RSA DER pin `e793c9b0…`, issuer
org “Sectigo Limited”, CN prefix “Sectigo Public Time Stamping CA ”), DigiCert
(`http://timestamp.digicert.com`, Trusted Root G4 DER pin `552f7bdc…`, issuer
org “DigiCert, Inc.”, CN prefix “DigiCert Trusted G4 TimeStamping ”), all
verification logic, and the four PEMs under `tsa_certs/` (byte-identical;
verified against every pin). Adaptations (documented in the module docstring):
`certs` defaults to the vendored package data, `openssl` defaults to
Homebrew/PATH OpenSSL ≥ 3, a local `sha256_file`, and query/receipt filenames
derive from the payload stem (`forecast.json` → `forecast.tsq`/`forecast.tsr`,
the #44 naming).

Semantics unchanged from #44: only the payload's SHA-256 imprint leaves the
host; attempts run in fixed order; any failure (transport, HTTP, rejection,
bad token, pin mismatch) fails over; verification is offline against the pinned
roots only — unsigned sidecars (`receipt.json`, written next to the sealed
forecast with payload hash, TSA id, signed time and attempts) are **never**
trusted to choose an anchor. A TSA outage does not unseal a forecast: the
funnel records `tsa_status: failed` and a later run retries while no receipt
exists (the signed time then honestly postdates the freeze).

## 5. launchd job (Original; not installed by this task)

Template `StartInterval 300`, `RunAtLoad false`, logs under the support dir.
The installer renders with `sed` tokens (absolute paths only; rejects
`| & < > ' \` in paths), lints with `plutil`, and **by default stops there**.
`--install` (lead/maintainer, after review) snapshots `src/bil` via
`git archive HEAD` into
`~/Library/Application Support/Basketball Intelligence Lab/availability-170-daily/runtime`
(records `REVISION`, re-install to update), import-checks the runtime, writes
the plist to `~/Library/LaunchAgents`, and bootstraps it. The #55 `pypdf`
dependency is injected via `PYTHONPATH` (`--pdf-dependency`, default the
availability-55 pdf-dependency dir, mirroring the running #55 job), and the
installer fails closed unless the chosen python imports `duckdb`, `numpy`,
`pypdf`. Suggested lead invocation (from the merged checkout):

```
scripts/install_availability_170_launchd.sh \
  --availability-root "$HOME/Library/Application Support/Basketball Intelligence Lab/availability-55" \
  --store "/Volumes/Mini SSD/code/basketball-intelligence-lab/data/raw/local-captures" \
  --output-root "/Volumes/Mini SSD/bil-m12v2-out/678/sealed-live" --install
```

(Defaults for `--bill-mill-dir`/`--box-*`/`--ei-ratings` are repo-relative to
the checkout the installer runs from; pass absolutes in the WT as done in the
rehearsal. Output root must stay outside the repo.)

## 6. Rehearsal evidence (Experimental)

Real runs against the private availability-55 data with `--now` replay clocks;
outputs under `/Volumes/Mini SSD/bil-m12v2-out/678/` (SSD, per lead resource
limits; heavy slots held where available, 2 threads):

| Run | Result |
|---|---|
| Installer dry-run render + `plutil -lint` | OK; nothing installed/loaded (verified: no plist in `~/Library/LaunchAgents`) |
| Replay `2026-11-28T21:32:00Z` (origin+2m for game `0022600297`) | `sealed: 1, pending_future_origin: 4`; forecast SHA-256 `11bfd5eed9a9d592468bf732734727e562eb8422661d143b323e196ca034ea7d`; real freetsa receipt signed `2026-12-15T05:35:05Z`, verified offline by the `verify` subcommand (`verified: 1/1`) |
| Idempotent rerun, same `--now` | `already_sealed: 1`; forecast bytes unchanged (same SHA-256) |
| Replay `2026-11-28T21:36:00Z` (origin+6m), fresh root | `missed_origin: 1, pending_future_origin: 4`; no forecast sealed |
| First replay attempt | **Failed after sealing**: funnel write raised `TypeError` (`date` in EI provenance not JSON-serializable). Fixed via `_ei_record()` ISO conversion + regression test; rerun in a fresh root (the partial root `replay-2026-11-28/` is retained as evidence; its receipt also verified) |

A full pass (loaders + decision + freeze, excluding the TSA round-trip)
measured ~3.5 s wall on this host, so a 5-minute launchd cadence leaves
minutes of margin inside each 5-minute freeze window (Inferred for live dates:
preload cost grows only with parent/box file sizes, not with games that day).

## 7. Live-readiness gaps the lead must close (Documented/Inferred)

1. **Daily roster snapshots (blocking for Dec+ live dates).** The Bill Mill
   alias-study on disk ends 2026-11-30 (manifest days Nov 27–30). For later
   dates the sealer correctly funnels `no_roster_snapshot` and seals nothing.
   Options: a daily Bill Mill capture into the same alias-study layout, or
   wiring `build_snapshot_from_sdv_parquet` (SDV rosters from the postgame
   capture store) behind an explicit flag — deliberately not done here to keep
   exact `run_benchmark` parity; both are maintainer decisions.
2. **Box feed freshness.** The 2026 box dir is the Nov-30 ESPN crosswalk (303
   games). December origins would still seal, but last-10 baselines would miss
   December played games (strictly-earlier still holds). The #668 feed-rebuild
   step (reconciled silver refresh) closes this; the sealer needs no change.
3. **Cadence alignment.** `StartInterval 300` + ~seconds of preload keeps the
   in-window probability high, but launchd drift means an origin landing just
   after a run waits ~5 min and can cross into `missed_origin`; the funnel
   makes this visible rather than silent. A tip-relative scheduler would be a
   separate design.
4. **TSA fragility.** Rehearsal freetsa succeeded (2026-12-15), after the
   Dec-9 HTTP 500 period noted in S11 — Experimental, single observation. The
   pinned Sectigo/DigiCert fallbacks remain the resilience story; forced-
   primary-failure is unit-tested with a mocked network + in-test local TSA.

## 8. Verification (Experimental; commands in the #678 handoff)

Synthetic suite: 19 tests (`test_availability_170_daily.py`,
`test_rfc3161_receipts.py`) cover in-window sealing, idempotency,
missed/pending/late/no-roster/EI gates, funnel merging, output-root refusal,
verbatim profiles, vendored pins, pin-mismatch rejection, mocked-network
fallback ordering, all-authorities-down fail-closed, wrong-digest and
unsigned-sidecar rejection. Full-suite, `ruff check`, `ruff format --check`
and `mypy src` (strict) results are recorded in
`docs/agent-runs/2026-12-15-issue-678.md`.
