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
| `scripts/launchd/com.basketball-intelligence-lab.availability-170-daily.plist.in` | launchd template, `StartInterval 120` |
| `scripts/install_availability_170_launchd.sh` | Renderer/installer, dry-run by default |
| `tests/test_availability_170_daily.py`, `tests/test_rfc3161_receipts.py` | Synthetic tests (32) |

All additive: no existing `src/` file was modified; `#44` runtime/plist/protocol
and the `#55` availability job/data are read-only inputs.

CLI (task contract):

```
python -m bil.models.availability_170_daily run \
  --availability-root <availability-55> --store <local-captures> \
  --output-root <outside-repo> [--now <ISO8601 with tz>] \
  [--ei-ratings <ratings.csv>] [--bill-mill-dir ...] [--box-prev-dir ...] \
  [--box-dir ...] [--season YYYY] [--roster-source auto|bill-mill|sdv] \
  [--live-feed-dir <live-feed-v1 root>] [--no-timestamp] [--certs ...] [--openssl ...]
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
  4-day cohort) — loading every historical day every 2 minutes would not scale.
  **Live source resolution (2026-12-15 follow-up, Documented):** the Bill Mill
  alias-study on disk is a development study frozen at 2026-11-30 (no daily
  job writes it); the installed `capture-pregame-rosters` job captures only
  movements/scoreboard/injuries (no rosters); the availability-55 runtime
  captures injury PDFs + schedule only. The live daily roster source that
  already exists is the `postgame_github` job's `sdv_nba_rosters` object
  (daily ~08:30 UTC in the same `--store`). `--roster-source auto|bill-mill|sdv`
  (default `auto`) therefore uses Bill Mill when a day snapshot exists, else
  the latest hash-verified SDV capture with `observed_utc` **strictly before
  the day's earliest T-30 origin** (`select_sdv_roster` /
  `build_snapshot_from_sdv_parquet`, effective = capture clock), with the
  movement overlay applied exactly as in the benchmark. The weekly mirror
  SDV roster exists but is strictly worse (Mondays only) and is not wired.
* **Box, live feed:** `--live-feed-dir <root>` accepts the #675 rebuild root
  (`<root>/<YYYY-MM-DD>/crosswalk`). The latest feed dated on/before the run
  day is validated fail-closed (receipt SHA-256 pin on
  `player_game_logs.parquet`, all-`exact` player crosswalk assert, manifest
  `clocks.available_at_utc`); feed captures carry that genuine capture clock
  into `box_at`, so December games enter baselines only once their feed
  existed. **Review B2 fix:** selection walks newest-first and requires
  `available_at <= earliest origin of the day` — a newer feed is skipped for
  an older eligible one (its captures would be discarded by `box_at`,
  silently sealing a previous-season-only baseline), and a per-game guard
  (`error` if current-season captures exist but none is visible at the
  origin) backstops it. No eligible dated feed → frozen `--box-dir` logs
  with the fallback recorded in the funnel; a missing root or corrupt
  eligible feed raises.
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
(`availability_minutes.py`). The sealer preloads games/parents/roster/EI first
(measured full passes of 3.5–7.3 s on the rehearsals below), loads box captures
only when a game is due (idle 2-minute runs skip the heavy duckdb loads; a game
that becomes due mid-run funnels `error` — never a degraded seal — and the next
run seals it), then decides earliest-origin-first per game:

| Status | Meaning |
|---|---|
| `sealed` | Built and frozen inside `[origin, origin+5min]` this run |
| `already_sealed` | `forecast.json` exists (idempotent rerun; bytes never rewritten) |
| `pending_future_origin` | `now < origin` |
| `missed_origin` | `now > origin+5min` (or inputs consumed the window) — **never sealed late** |
| `late_schedule` | `schedule_available_at > origin` (benchmark parity) |
| `no_roster_snapshot` | No eligible roster snapshot (Bill Mill absent and no pre-origin SDV capture) |
| `ei_not_predating_origin` | Pinned EI `as_of` not strictly before the origin |
| `error` | Forecast construction raised `ValueError` (reason recorded) |

**Cadence / miss probability (Inferred; corrected after review B1).** The
window stays `(origin, origin+5min]`; robustness comes from cadence, not from
widening it. Sealing is **two-phase**: every game is decided/sealed first,
then a receipt pass runs under a bounded per-run TSA budget
(`--timestamp-budget-seconds`, default 120 s of clock time; overflow records
`tsa_status: budget_exhausted` and retries next run) — a slow/down TSA can
never consume a later game's window (regression-tested with a mocked 70 s/
attempt TSA). With `StartInterval 120` and measured sealing ≤ ~10 s after a
start, at least two starts fall inside every window under perfect periodicity
— miss probability ≈ 0 absent sleep/coalescing. For a random origin phase
against an effective period `G` (with ~290 s of usable window), `P(miss) ≈
max(0, 1 − 290/G)`: the old 300 s cadence already implied ≈3% per origin even
with zero drift, while 120 s needs a >2.4× stretch (sleep, launchd coalescing,
machine load) before any miss is possible. Misses remain funnel-visible
(`missed_origin` with the run history), never silently late-sealed.

Per-day funnel: `<output-root>/<YYYY-MM-DD>/funnel.json` (Eastern date of the
run instant), merged across the day's 2-minute runs (latest per-game record,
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

Template `StartInterval 120`, `RunAtLoad false`, logs under the support dir.
Optional `--live-feed-dir` (installer arg; omitted → the two plist lines are
dropped and frozen box logs are used).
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
  --output-root "/Volumes/Mini SSD/bil-m12v2-out/678/sealed-live" \
  --live-feed-dir "/Volumes/Mini SSD/code/basketball-intelligence-lab/data/processed/2026-27/live-feed-v1" --install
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
| Installer dry-run v2 (with/without `--live-feed-dir`) | Both render + `plutil -lint` OK; `StartInterval 120`; feed lines dropped cleanly when omitted (`render2/`, `render3/`) |
| **December replay `2026-12-14T23:32:00Z`** (origin+2m, 3 games tipping 19:00 ET) | `sealed: 3, pending_future_origin: 8` in 7.3 s. Roster: `auto` → **SDV** capture `2026-12-14T08:30:08Z` (Bill Mill absent for December), hash-verified. Box: **live-feed** `2026-12-14` selected (pin `fc32871f…`, avail `08:30:11Z`). All six team coverages `availability`. Forecast SHA-256s `7f9a9653…`, `5e1de099…`, `514889be…`; freetsa receipts verified 3/3 offline |
| **December replay `2026-12-12T21:32:00Z`** (origin+2m, fresh root) | `sealed: 1, pending_future_origin: 7` in 5.0 s. Roster: SDV capture `2026-12-12T08:30:09Z` (strictly pre-origin; Dec-13/14 captures on disk correctly excluded by the cutoff). Box: live-feed has no subdir ≤ Dec-12 → recorded frozen-box-dir fallback. Forecast `eaad0314…`, freetsa receipt verified 1/1 |
| **Review-r1 fixes + Dec-14 replay** (`replay-dec14-r1/`, slot held) | Two-phase sealing, feed walk-back/guard, verify window checks (chain + `origin≤generated≤frozen≤origin+5` + signed within `[frozen, frozen+24h]`), funnel provenance merge, installer preflight. Replay: `sealed: 3, pending: 8` in 8.0 s; payload SHA-256s **identical** to the pre-fix run (deterministic); `verify` 3/3 chain+window (signed lag ≈6.5 h is the replay-clock artifact — live receipts land in seconds). Installer renders v3 lint OK; missing-EI preflight rejects exit 66 |

A full pass measured 3.5–7.3 s wall on this host, so at a 120 s cadence each
5-minute window offers at least two starts with minutes of margin (see §3).

## 7. Remaining live-readiness gaps (Documented/Inferred)

1. **Roster source: resolved for live use.** December replays seal on the
   daily SDV capture (2026-12-12/14 evidence above). What is still missing is
   only a *daily Bill Mill* capture — not needed unless the lead prefers
   benchmark-identical roster objects for December days; SDV + movement
   overlay is the smallest admissible live path wired here. Note the SDV
   snapshot is rebuilt from the season roster file each run (527 players,
   ~seconds) and same-day movements after the 08:30 UTC capture apply through
   the existing overlay.
2. **Box feed freshness: resolved mechanically, cadence owned by #675.** The
   sealer consumes `<live-feed>/<date>/crosswalk` whenever its lead installs
   the daily rebuild; until then the frozen Nov-30 crosswalk fallback applies
   (recorded in the funnel, baselines stale but strictly-earlier).
3. **Cadence alignment: mitigated, not eliminated.** 120 s interval + EDF +
   lazy box loads make a miss require sleep/coalescing-scale disruption
   (§3 formula); a tip-relative scheduler would be a separate design.
4. **TSA fragility.** Rehearsal freetsa succeeded repeatedly (2026-12-15,
   5 receipts), after the Dec-9 HTTP 500 period noted in S11 — Experimental.
   The pinned Sectigo/DigiCert fallbacks remain the resilience story;
   forced-primary-failure is unit-tested with a mocked network + in-test
   local TSA, but no live fallback round-trip has been forced (primary kept
   succeeding).
5. **#55 parent gaps by date.** E.g. 2026-12-13 has schedule but zero report
   parents on disk (Experimental probe): those games would seal baseline-only
   (`no_eligible_report`), funnel-visible — a #55 capture completeness issue,
   not a sealer defect.

## 8. Verification (Experimental; commands in the #678 handoff)

Synthetic suite: 32 tests (`test_availability_170_daily.py`,
`test_rfc3161_receipts.py`) cover in-window sealing, idempotency,
missed/pending/late/no-roster/EI gates, funnel merging, output-root refusal,
SDV roster selection (strictly-pre-origin, corruption fail-closed) and
snapshot build, live-feed selection/validation (pin mismatch, non-exact
crosswalk, future-dated exclusion, capture-clock walk-back), B1 slow-TSA
two-phase regression, B2 degraded-baseline guard, earliest-deadline ordering,
empty-capture guard, empty-target-dir mislabel, deadline relabel, funnel
provenance merge, verify signed-time window, lazy box loading, verbatim
profiles, vendored pins, pin-mismatch
rejection, mocked-network fallback ordering, all-authorities-down
fail-closed, wrong-digest and unsigned-sidecar rejection. Full-suite,
`ruff check`, `ruff format --check`
and `mypy src` (strict) results are recorded in
`docs/agent-runs/2026-12-15-issue-678.md`.
