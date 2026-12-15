# #680 — Amended 2026–27 prospective preregistration v2 (ADR-0080)

**December 15, 2026 · Pre-enrollment registration · no enrollment performed**

Module: `src/bil/evaluation/m12_preregistration_v2.py`
(`bil.evaluation.m12_preregistration_v2`, version
`m12-preregistration-v2-issue-680-v1`). Tests:
`tests/test_m12_preregistration_v2.py` (31 synthetic tests).
Real runs (outside the repo, exclusive-create):

- Power: `/Volumes/Mini SSD/bil-m12v2-out/680/power-jan1/power.json`,
  file SHA-256 `e8f9639d3a27ca0a0d7f9abe3e2cbb45ef615977d81c5dfd2058411a702ea3b8`
  (supersedes pre-amendment `power/power.json` `bddd3aa8…`, `n=701`).
- Dry-run freeze: `/Volumes/Mini SSD/bil-m12v2-out/680/dry-run-jan1/manifest.json`,
  file SHA-256 `8bcb748afaf123c3ceb53d1a936e0da3775292524c5d8ab8123a491909ba3d6c`,
  canonical (records_digest) SHA-256
  `9e2479867117809b5cdfc3479e5ab8a68d7ae7c196a361a184dcdff8ce231afb`,
  module SHA-256 `f7131d29b95855f50f018f6409f25442290d7dc87e78cd1f4d3cc24d373b41f5`,
  RFC3161 receipt `manifest.tsr` (freetsa, signed 2026-12-15T16:14:43.514000+00:00);
  `verify` re-derives the manifest offline including the receipt.
  (Supersedes pre-amendment `dry-run-r2/manifest.json` `ef50f606…`, module
  `797da247…`, `n=701` / 14 weeks, which does not verify against HEAD.)

The #572 module, its manifest family, and every frozen pin are untouched
(ADR-0051): this module imports #572 constants (`required_games`,
`sd_paired_sqerr_from_width`, thresholds, safeguards, feature allowlist /
rejection list, `SCHEDULE_POLICY`) and adds the amended protocol. #44 (through
2027-01-15) and the #55/#170 availability-minutes protocol keep their own
trials. **No enrollable freeze was produced**: the dry-run manifest is
labelled `dry_run_not_enrollable` (enrollment-eve re-pin still pending;
epm_v2 digest is the #696 candidate pending review).

Labels: **Documented** = read in code/files or recomputed this run;
**Original** = the amended registration design introduced here. Power
derivations are recomputed in code, never asserted.

## What is registered (lead decisions 1–9)

### 1. Window and denominator (Documented; amended 2026-12-15)

> **2026-12-15 pre-enrollment amendment (maintainer-authorized):** Window start moved from `2027-01-04` (Mon) to **`2027-01-01` (Fri)** and enrollment-eve re-pin/freeze moved from `2027-01-03` to **`2026-12-31`** (`REPIN_EARLIEST` `2026-12-29 ET`) so the prospective trial starts with 2027. The 2026-12-14 baseline pin (`24762cf3…`) is untouched; its in-window count increases by the 24 games on Jan 1–3 (`701 → 725`).

Regular-season games (game_id prefix `002`) with ET `game_date` in
**[2027-01-01 (Fri), 2027-04-11 (Sun)] = 15 Monday–Sunday weeks** (1 partial
opening week Jan 1–3 with 24 games + 14 full weeks Jan 4–Apr 11 with 701 games).
Fixed stopping at window end; no early stop, no extension, no interim outcome
looks (receipt counts only). The 2026-12-14 denominator pin
(`pin.json` SHA-256 `24762cf39ece…f0273`, schedule SHA-256 `e4f6a035…b980`)
contains **725** window games over 15 nonempty weeks; the first
enrolled tip is **2027-01-01 17:00 ET** (`0022600486`; six `002` games on Jan 1,
ten on Jan 2, eight on Jan 3).

An enrollment-eve **re-pin on 2026-12-31 is required** before any enrollable
freeze (eve window `[2026-12-29 ET, first tip)`): a fresh copy + hash + RFC3161 of the then-current schedule snapshot
by the same procedure as the 2026-12-14 pin (`repin` subcommand), then
`check-denominator` diffs re-pin vs the 2026-12-14 pin (added / removed /
changed window games by game_id, date, tip, teams, neutral flag).

Schedule correction rules (v2, registered in the manifest):

- postponed games leave the denominator unless played inside the window;
- games rescheduled into the window enter it;
- NBA Cup knockout games count only if regular-season (`002`) games.

**Explicit amendment:** #572's imported correction 3 keeps a postponed /
cancelled game that moves out of the window *in* the denominator. The v2
rule above amends that one rule per the #680 lead decision; the #572 text is
imported verbatim into the manifest (`corrections_base_572`) with the
amendment noted, and `#572` itself is unmodified. All other #572 corrections
(same-ID revision known by the origin governs; post-origin tip/team/
orientation change stays in the denominator and counts against coverage;
in-window same-ID reschedule keeps its single enrollment) are inherited.

### 2. Gates (amends #572)

≥13 nonempty weeks **and** ≥500 paired, verifiably scored games **and** ≥95%
of the re-pinned expected denominator paired+scored across all retained
primary arms. The ≥20-week #572 gate is amended to ≥13 because 15 weeks remain
(1 partial opening week + 14 full weeks), leaving slack while keeping the
fixed-stop window intact.

### 3. Primary loss and decision rule (unchanged from #572)

Final margin RMSE (home − away, overtime included). Against **each** retained
primary control: point-estimate reduction ≥ max(0.05 pt, 1% relative), paired
Monday-week cluster 95% interval wholly below zero (10,000 draws, seed 535),
plus safeguards (win log-loss degradation ≤ 0.001, |mean margin error| ≤ 1,
|home-win bias| ≤ 0.02) and calibration/coverage reporting. All constants
are imported from #572 / `m12_frozen_candidate`, not retyped.

### 4. Controls, floors, intersection–union (Original registration)

Primary controls are the lean arms **`ei_daily`, `darko_dpm`, `epm_v2`** —
each forecast through the same frozen game layer — plus each arm's
matched-minutes variant (#678 sealed vectors) as a secondary control.
Identity registrations (copied, because #679 is not yet on main and is
therefore not imported; they must equal #679's `LEAN_ARMS` /
`LEAN_IDENTITIES` when it lands, and the module notes say so):

| Arm | Digest | Source |
|---|---|---|
| `ei_daily` | `d68bcb1c345d…aa1b655` | ADR-0079 (`EI_REFRESH_CONFIG_ID_PIN`, on main) |
| `darko_dpm` | `7771916d6104…5469b1` | #676 `bil.models.darko.live_2027` |
| `epm_v2` | **not final** — required `--epm-v2-digest`, no default | #679 provisional candidate superseded by the #696 calendar-fix candidate `17443834…9ed9c`, in turn superseded by the #697 mandatory-pin candidate `20ff3594…29d48` registered by ADR-0081 (final only via recomputation from the producer module) |

Per-control floor: a control stays primary only with on-time sealed forecasts
for ≥95% of the denominator; below the floor it is **demoted to diagnostic
mechanically** (pre-specified, no discretion). If zero controls remain
primary, the registered outcome is readiness no-claim. The challenger must
pass against **every** retained primary control: an intersection–union test,
whose size is bounded by the largest component size, so no multiplicity
correction is required (rejection requires all component rejections).

### 5. Power — derived (see tables below)

Method (imported #572 delta method): for per-game squared-error differences
`d`, SE(ΔRMSE) = sd(d) / (2·RMSE·√n). CI-only power at true reduction δ is
Φ(δ/SE − z₀.₉₇₅); joint-gate power (point gate **and** interval gate, §3) is
Φ((δ − g)/SE) with g = max(0.05, 1%·RMSE, z₀.₉₇₅·SE) — the #649 analytic
gate form. Two anchors:

- **Adopted (#572):** sd(d) recovered from the #570 pooled-Gold paired CI
  (width 0.158677, n=2,455, control RMSE 13.934452) = **55.896144**.
- **Empirical darko (#649):** sd(d) = **54.704** (ten-arm vs
  `projected_darko_dpm` actual paired errors, n=2,455, 50 weeks), evaluated
  at the adopted RMSE as the labelled common scale (the #649 record pins no
  separate darko RMSE for this pairing).

The adopted anchor has the larger SD and is **binding**.

**Binding anchor (sd=55.896, RMSE=13.934) — MDE and power**

| n | SE | Gate g | MDE80 (CI-only) | MDE80 (joint gate) |
|---:|---:|---:|---:|---:|
| 500 | 0.089697 | 0.175802 | 0.2513 pt | 0.2513 pt |
| 725 (pinned window, Jan 1–Apr 11) | 0.074489 | 0.145996 | 0.2087 pt | 0.2087 pt |

At these n the interval term (1.96·SE) dominates the floor/1% terms, so the
CI-only and joint-gate numbers coincide. Power at the pinned n=725
(per-control joint gate; k=3 column = independence approximation, union
lower bound in `power.json`):

| True effect | Power (1 control) | Joint k=3 (indep.) | Joint k=3 (union LB) |
|---|---:|---:|---:|
| 0.05 pt (floor) | 0.099 | 0.001 | 0.000 |
| 0.10 pt | 0.268 | 0.019 | 0.000 |
| 1% (0.1393 pt) | 0.464 | 0.100 | 0.000 |
| 0.20 pt | 0.766 | 0.449 | 0.297 |
| 0.30 pt | 0.981 | 0.943 | 0.942 |

Required games (CI-only, imported #572 `required_games`) at the 1% effect:
**1,627** for the binding anchor — more than twice the 725-game window.
Darko-anchor sensitivity (non-binding): MDE80 at n=725 is 0.2042 pt; power at
1% is 0.481 per control. Full per-effect tables for both anchors and both n
are in `power.json` and recomputed in the manifest.

**Honest reading (registered):** this 15-week window is powered at 80% only
for effects ≥ ≈0.21 pt against a single control, and joint passage against
three retained controls needs effects near 0.30 pt. A non-significant result
is therefore registered as **“inconclusive”, never “no improvement”**, and
the achieved interval width is always reported. The lead decision registers
the window with this sensitivity stated, rather than reproducing #649's
infeasibility as a silent no-go on different grounds (controls, challenger
gate, and denominator are now separately specified and mechanical).

**Win log loss — safeguard-only, not powered (Documented search).** No
per-game paired log-loss output for #570/#571/#649 exists under
`ROOT/data/processed` (searched 2026-12-15). The #570 record publishes only
the pooled Δlog-loss point estimate (+0.0069) without a paired interval; the
ephemeral `/private/tmp` fixture is not a durable ROOT artifact a
registration can pin; the #170 log-loss interval (n=26, EI
availability-minutes contrast) is a different contrast and was rejected.
Log loss therefore remains a #572 safeguard (≤0.001 degradation) with
achieved width reported; non-significance is never read as proof of no
degradation.

**Minutes MAE — secondary claim, derived from the on-disk #170 benchmark.**
`data/processed/2026-27/issue-170-availability-benchmark-v1/results.json`
(game-cluster paired bootstrap of pooled MAE difference, candidate −
baseline): ΔMAE −1.3131, 95% CI [−1.6321, −0.9957] over 26 games / 798 player
rows. Planning SE = width/(2·z₀.₉₇₅) = **0.16235** at n=26, scaled as
√(26/n): SE = 0.03702 at n=500, **0.03074 at n=725**; **MDE80 = 0.1037 min**
(n=500) / **0.0861 min** (n=725). Power (CI-only) at n=725: 0.37 at 0.05 min,
0.90 at 0.10 min, ≈1.00 at ≥0.25 min. Registered claim: its own denominator
(window games with both team receipts and an eligible baseline,
intention-to-forecast per the #170 protocol; MAE aggregated per team-game
then over games), contrast availability-aware minutes minus projected-minutes
control, threshold = 95% Monday-week paired interval wholly below zero
(10,000 draws, seed 170 per #170); secondary only, never gates the primary.
Caveat (registered): the dev cohort spans 2026-11-27..30 (Fri–Mon, two
Monday-weeks), so the derived game-cluster SE is an optimistic lower bound
on the prospective week-cluster MDE; achieved week-cluster width governs
the reported result. (The width→SE step assumes approximate normality,
defensible here: the published CI is near-symmetric around −1.3131,
distances 0.3190 / 0.3174.)

### 6. Closing-market diagnostic (eval-only)

From the #489 market store (`ROOT/data/raw/local-captures/market-eval`,
read-only; schema inspected in `bil.data.market_eval` source only — no
enrolled-date values were read). Row schema fields (names only):
`espn_event_id, espn_home_team_id, espn_away_team_id, provider, details,
spread, home_spread, spread_basis, over_under, moneyline_home,
moneyline_away, scheduled_tip_at, captured_at`. Diagnostics scored **after
window close only**, zero decision weight: closing spread → margin RMSE
(predicted home margin = −`home_spread`, `details` basis only, otherwise
unavailable) and de-vigged moneyline → log loss (normalized American-odds
implied probabilities). The store module is deliberately not imported here;
forecast/builder field names are normalized (camelCase split, lowercase,
non-alphanumerics stripped, tokenized) and rejected when any token/substring
matches a market token (spread, moneyline, ml, odds, line, total, vig,
price, closing, opening, juice, book, espn, provider…), a normalized
market-schema field, or any #572 forbidden substring
(`validate_no_market_fields`, bypass-tested in r1: `homeSpread`,
`home_spread_pts`, `overUnder`, … are rejected). The closed #572 allowlist
(`validate_features`) remains the primary barrier; the helper is
defense-in-depth for arbitrary builder field names.

### 7. Challenger gate

`--challenger-verdict <json>` (produced later by #666/#667) with exactly:
`dev_gate_passed` (bool), `core_config_sha256`, `game_config_sha256`,
`ratings_sha256` (lowercase 64-hex or null; uppercase rejected),
`evidence_paths` (list of strings).
Fail-closed: a passed verdict requires all three hashes and nonempty
evidence paths; any malformed field refuses the freeze. Passed →
scope `challenger_vs_lean_controls` with the hashes pinned; absent or failed
→ scope `controls_only_diagnostic` (no beat claim; controls still scored for
qualification).

### 8. Freeze mechanics and the dry-run manifest

`freeze` writes canonical JSON (sorted keys) exclusive-create outside the
repo, seals it (`records_digest`), RFC3161-timestamps `manifest.json`
(vendored freetsa→Sectigo→DigiCert profiles; `--no-tsa` only for tests/dry
runs and never for an enrollable manifest), and writes `freeze-receipt.json`.
Review-r1 hardening (B1–B5): an enrollable freeze requires **all of** —
(a) a validated re-pin record: `pin.json` with `pin_kind=enrollment_eve`,
listed file SHAs matching the copied files, `pinned_at_utc` on/after
2026-12-29 ET and strictly before the first tip, a verified RFC3161 receipt
whose `signed_at` is after the baseline pin's `signed_at` and before the
first tip, and a pin hash differing from the 2026-12-14 baseline;
(b) `--epm-v2-digest` equal to the method digest **recomputed** from
`bil.models.epm.v2_live_2027` (candidate/placeholder/other digests are
dry-run only; while PR #696 is open the module is not importable on this
branch, so no enrollable freeze is producible — the intended state);
(c) the system UTC clock (`--now` is dry-run/test-only, must be
timezone-aware, and is refused for enrollable freezes), strictly before the
first tip (2027-01-01 17:00 ET). `--allow-missing-repin` forces
`status: dry_run_not_enrollable`. `verify` is fail-closed: the RFC3161
receipt is required (missing/unreadable/`--receipt` absent ⇒ nonzero exit),
`freeze-receipt.json` is cross-checked field-by-field, denominator pins are
reloaded from disk (`--denominator-dir` required; `--repin-dir` required for
enrollable manifests — the expected re-pin record is rebuilt from the
disk-loaded record, never the manifest's self-recorded copy, and
baseline.signed_at < repin.signed_at ≤ created_at < first tip is enforced),
the expected manifest is rebuilt from registered constants plus those pinned
inputs and compared field-by-field (any resealed drift in safeguards,
thresholds, seed/draws, created_at, first_tip, pins, window count, or power
fails), a dry-run can never verify as enrollable, and the time rule
`created_at ≤ signed_at ≤ created_at+24h` with `signed_at < first tip` is
enforced. The manifest records `last_inspected_game_date: 2026-12-14` and
discloses the #44 overlap (2027-01-01–2027-01-15, 15 days).

Dry-run summary (real run above, `dry-run-jan1/`): status `dry_run_not_enrollable`, scope
`controls_only_diagnostic` (no verdict supplied), denominator = 2026-12-14
baseline pin (**725** window games, **15** weeks, first tip `2027-01-01 17:00 ET`), epm digest
`17443834…9ed9c` classified `final_registered_recomputed` (`final: true`, now
that PR #696 is on `main`; still dry-run because `--allow-missing-repin` was
used pending the `2026-12-31` re-pin). **(#697/ADR-0081 supersession:** the
recomputed final digest is now `20ff3594…29d48`; a fresh dry run must supply
that value.) **This is not an enrollable freeze**
and must not be treated as one.

### 9. Retraining policy

Ratings pins, game-layer config/heads/calibration, and challenger configs
are frozen at freeze; no refits informed by window outcomes. The only
permitted updates are each producer's registered daily rolling update on
strictly earlier-only data: `ei_daily` strict-rolling on games dated strictly
before the cutoff under the ADR-0079 config; `darko_dpm` `fit_dpm_as_of` on
possessions/box strictly before the cutoff (`fit_through` strictly before
`as_of_date`); `epm_v2` per-origin snapshot (`as_of_date` + per-rebuild
`input_digest`; calendar-origin constraint pending the #696 fix);
matched-minutes sealed vectors within origin…origin+5 min (#678). Any
config/identity change needs a fresh registration and window.

## Verification

- Targeted: 31 synthetic tests passed (power hand-values incl. the 1,627
  required-games cross-check and minutes SE scaling; gate boundaries; 95%
  floor demotion; zero-control no-claim; intersection–union; verdict
  fail-closed cases; market math incl. de-vig 18/28 and normalized field
  rejection incl. r1 bypass names; window/diff pure functions; freeze
  refusals incl. at-first-tip, non-final epm, and invalid re-pin records;
  resealed-tamper + forged-enrollable verify attacks; TSA time-window
  attacks; exclusive-create and repo-output refusal via CLI; fail-closed
  verify CLI (missing receipt, sidecar tamper); repin + check-denominator
  on synthetic parquet).
- Real `power` (`power-jan1/`) and dry-run `freeze` (`dry-run-jan1/`) runs
  above; offline `verify` passes including the freetsa receipt (signed
  `2026-12-15T16:14:43.514000+00:00`).
- Full-suite / ruff / mypy results are recorded in the #680 handoff
  (`docs/agent-runs/2026-12-15-issue-680.md`).

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
cd "$ROOT"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.evaluation.m12_preregistration_v2 \
  power --schedule "$ROOT/data/processed/2026-27/schedule-denominator-v1/2026-12-14/schedule.parquet" \
        --pin "$ROOT/data/processed/2026-27/schedule-denominator-v1/2026-12-14/pin.json" \
        --out-dir "/Volumes/Mini SSD/bil-m12v2-out/680/power-jan1"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.evaluation.m12_preregistration_v2 \
  freeze --denominator-dir "$ROOT/data/processed/2026-27/schedule-denominator-v1/2026-12-14" \
         --epm-v2-digest 20ff359459530aef0291ab6ec83b01edfd221f4dce4c671ee4d3e15885229d48 \
         --allow-missing-repin --out-dir "/Volumes/Mini SSD/bil-m12v2-out/680/dry-run-jan1"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.evaluation.m12_preregistration_v2 \
  verify --manifest "/Volumes/Mini SSD/bil-m12v2-out/680/dry-run-jan1/manifest.json" \
         --denominator-dir "$ROOT/data/processed/2026-27/schedule-denominator-v1/2026-12-14"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest -q tests/test_m12_preregistration_v2.py
```

## Limitations and deviations

- Earlier dry-run directories (`.../680/dry-run/`, `.../680/dry-run-final/`,
  `.../680/dry-run-r1/`, `.../680/dry-run-r2/`) and `.../680/power/` were
  superseded (market-lineage string fix, review r1/r2 hardening, and the
  2026-12-15 Jan-1 window amendment); `dry-run-jan1/` and `power-jan1/` are
  the authoritative dry-run artifacts for the committed module SHA.
- Operational (N4): `freeze` writes `manifest.json` before timestamping, so
  a TSA failure leaves an unreceipted manifest that exclusive-create refuses
  to overwrite — remove the output dir manually to retry. `repin` validates
  source files against a source pin when one is present.
- The epm_v2 digest used in the dry run is the #696 candidate supplied by the
  lead (calendar fix landed locally on the #677 branch, commit `6b24f71`, not
  yet merged) in place of the prompt's `PENDING-<placeholder>`; it is
  labelled `candidate_696_pending_review` in the manifest and the freeze
  remains dry-run. `--epm-v2-digest` stays a required parameter with no
  default.
- #679 lean constants are copied registrations with an explicit parity note,
  not imported (the #679 worktree is not on main); a parity check against
  #679's `LEAN_ARMS`/`LEAN_IDENTITIES` is required when #679 lands. The
  #679-provisional epm candidate (`7b202f49…`) is recorded as superseded.
- #572 correction 3 is amended explicitly (see §1); no other #572 rule is
  changed, and no #572 file is modified.
- Power is sensitivity-limited by design honesty (§5): the registration does
  not manufacture feasibility at the 1% effect. Week-cluster prospective
  intervals will generally be wider than the game-cluster planning SEs used
  here (both anchors are game-cluster-derived, as in #572/#649).
- The minutes planning SE derives from a 26-game Fri–Mon dev cohort; it is
  registered as an optimistic lower bound, with the prospective week-cluster
  interval governing the actual secondary claim.
- Review r1 (B1–B6) hardening: fail-closed verify (required receipt +
  sidecar cross-check + disk denominators + field-by-field rebuild),
  validated enrollment-eve re-pin, recomputed-final epm gate (PR #696 still
  OPEN at r1, so enrollable remains refused on this branch), `--now` dry-run
  gating with timezone enforcement, and normalized market-field rejection.
  The #679 worktree now registers the same `17443834…` epm candidate; the
  earlier `7b202f49…` draft is recorded as superseded. (#697/ADR-0081: both
  are now superseded by `20ff3594…`; the enrollable path recomputes the
  digest from the producer module and picks up the new value.)
- Review r2 (B7): verify no longer trusts the manifest's recorded re-pin
  record — for enrollable manifests `--repin-dir` is required, the expected
  re-pin record is rebuilt from the disk-loaded (crypto-verified) record and
  compared field-by-field, and the chronology chain
  baseline.signed_at < repin.signed_at ≤ created_at < first tip is enforced
  (builder and verifier). Regression test: reviewer forged-enrollable
  attack with final digest supplied fails without/with mismatched disk
  record. Market helper also catches joined `ml` (ML/mL acronyms).
