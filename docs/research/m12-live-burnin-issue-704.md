# #704 — Live burn-in checker and 2026-12-31 enrollment-eve freeze (#668, ADR-0080)

**December 15, 2026 · Checker + runbook · no enrollment performed**

Module: `src/bil/evaluation/m12_live_burnin.py`
(`bil.evaluation.m12_live_burnin`, version `m12-live-burnin-issue-704-v1`).
Script: `scripts/m12_enroll_freeze.sh`. Tests:
`tests/test_m12_live_burnin.py` (12 synthetic tests). Real rehearsal
outputs (outside the repo, exclusive-create) are listed under
“Rehearsal evidence” below.

Labels: **Documented** = read in code/files or produced by the runs
quoted here; **Original** = the checker/join/runbook design introduced
here. No existing `src/` file was modified (additive only);
`scripts/m12_lean_daily.sh` and `m12_qualify_lean.py` were read, not
edited.

## What was built

### Daily checker (`day --date D`)

For each scheduled regular-season game (game_id prefix `002`) on ET
date `D` in the pinned schedule denominator it reports:

- **Sealing:** `#170` funnel status mapped to `sealed_on_time` /
  `missed_origin` / `pending` / `absent` / `failed` (raw funnel status
  preserved), plus payload presence.
- **Receipts:** offline RFC 3161 verification reusing the #678
  `verify_sealed_day` (token chain *and* the
  `origin <= generated <= frozen <= origin+5min` plus
  `frozen <= signed <= frozen+24h` windows). A game counts toward the
  gate only as `sealed_on_time` **and** receipt `ok`.
- **#489 captures:** lineup and eval-only market presence/count strictly
  before each tip (see join rule below). Presence/counts/clocks only —
  market values are never read into the output (whitelist extraction;
  a synthetic test plants sentinel spread/detail values and asserts
  they never appear).
- **Lean controls:** the day's lean-daily evidence (`evidence.json`
  preferred, else latest `evidence-*.json` under
  `<lean-root>/<D>/`): per-arm status/conditions/blocker, per-arm and
  day wall seconds, recorded peak RSS, and EPM v2 headroom against the
  4 GiB (4096 MiB) guard from #679. No evidence file is a recorded
  `no_evidence_for_date` condition, not an error; an unverifiable
  evidence digest is recorded as `evidence_unverifiable`.

Writes `<out>/day/<D>.json` exclusive-create, outside the repo
(refuses overwrite and in-repo paths). Exit 0 on a written report,
2 on error (a report of missed games is data, not a checker failure).

### Range summary (`summary --start D1 --end D2`)

Aggregates day files (recomputing any missing day; an existing corrupt
or wrong-version day file is an error, exit 2), applies the overall
gate `sealed_on_time_with_verified_receipt / scheduled >= 0.95`
(per-day fractions reported alongside), reports lineup coverage, EPM
v2 max recorded peak RSS + headroom, and lean verdict counts. Writes
`<out>/summary/<D1>_<D2>.json` exclusive-create and prints a short
markdown table for posting to #668. Exit **0** gate pass, **3** gate
fail (including a zero-scheduled range), **2** error.

### Join rule for #489 captures (Original; documented ambiguity)

Captures key on ESPN event ids; the schedule keys on NBA game ids;
no id map is stored in either layout (**Documented** from the
manifest/store schemas and `availability_489_eval`, which takes the
join as caller-supplied input). The checker therefore joins an ESPN
event to a scheduled game by **scheduled tip instant** (scoreboard
`date` / stored `scheduled_tip_at` vs schedule `start_time`); when
several games share a tip instant, the scoreboard home/away
abbreviations (mapped through the copied NBA team-id table, parity-
tested against `bil.data.espn_box_crosswalk`) must disambiguate,
otherwise the event is recorded `ambiguous` and counts for no game.
Lineup count = pre-tip observations of the mapped event; market
count = accepted stored rows captured strictly before tip. The
eval-only store is read directly from its manifests/row objects
(filesystem layout only): the lineage guard
(`tests/test_market_eval_lineage.py`) forbids importing or literally
naming that store's segment anywhere under `src/bil` outside its
allowlist, so **this module deliberately neither imports it nor
contains the literal segment string** (a test asserts both). This is
presence/count instrumentation, not a forecast input: no market
value reaches any output field.

### Enrollment-eve script (`scripts/m12_enroll_freeze.sh`)

Deterministic, fail-fast sequence under
`/Volumes/Mini SSD/bil-m12v2-out/680/enroll/<UTC run stamp>/`
(exclusive run dir; `burnin/ repin/ freeze/ logs/ status.txt`):

1. **Burn-in gate:** `m12_live_burnin summary` over
   `2026-12-16..(today ET − 1)` must exit 0.
2. **Re-pin:** `m12_preregistration_v2 repin` from the latest schedule
   denominator snapshot into `<run>/repin` (the module's expected
   pin layout: `schedule.parquet` + `pin.json` + RFC 3161 receipt).
3. **Diff:** `check-denominator` old (2026-12-14 baseline) vs new,
   printed and saved.
4. **Freeze:** `freeze --denominator-dir <baseline> --repin-dir <repin>
   --challenger-verdict …/challenger-verdict-r2.json
   --epm-v2-digest <recomputed>`. The digest is recomputed in-script
   by calling `recompute_epm_final_digest()` from the installed
   module — never hard-coded. If recomputation returns empty, a
   non-dry run refuses; a dry run falls back to the module's labelled
   candidate constant (the script reads the constant from the module,
   it does not embed the value).
5. **Verify:** `verify --denominator-dir <baseline> --repin-dir <repin>
   --challenger-verdict …` (the verdict path is also required by the
   module verifier whenever the manifest carries a verdict).

A final status block is printed and saved to `status.txt`. Non-dry
runs are refused (exit 2, before creating any output) outside
`[2026-12-29 ET, 2027-01-01 17:00 ET)`. `--dry-run` passes the
module's dry-run flag (`freeze --allow-missing-repin`, manifest
labelled `dry_run_not_enrollable`), records a failed/empty burn-in
gate without aborting, and otherwise runs the identical sequence. It
deliberately does **not** pass `--no-tsa`: a `--no-tsa` freeze writes
no `manifest.tsr`, and the module `verify` CLI refuses such a
manifest (“missing RFC3161 receipt”), so a no-TSA rehearsal could
never demonstrate the verify step. Real RFC 3161 receipts are taken
in both modes; only enrollability differs.

## Rehearsal evidence (2026-12-15, all exclusive-create outside repo)

- Day reports in `/Volumes/Mini SSD/bil-m12v2-out/704/day/`:
  - `2026-12-14.json` SHA-256
    `db01460ef2c6ca0227027398c7c8c770851690d7ccf9e8a77ca075301b2c2ecf`
    — 11 scheduled, all `absent` (the live sealer/funnel starts
    2026-12-15; Dec 14 predates it), lineup 0, market 0, lean
    `no_evidence_for_date`. Honest pre-install baseline, not a
    burn-in failure of the Dec 16–30 window.
  - `2026-12-15.json` SHA-256
    `a4c3453b0bccfa509eec45fa5a16f3cb0e520bbf05b45b8b82ff3c380bd24c9a`
    — 2 scheduled (`0022600366` 20:00 ET, `0022600367` 23:00 ET), both
    `pending` at rehearsal time (tips later that evening), market
    present before tip for both (4 accepted capture rows each at
    rehearsal time, joined by unique tip instant to ESPN events
    `401910115`/`401910116`), lineup 0 (the 90-minute lineup window
    had not opened yet that day), lean `no_evidence_for_date` (the
    lean-daily job was not yet installed).
  - `summary/2026-12-14_2026-12-15.json` SHA-256
    `5e90bd15591ed3fe6d22d7f224434fc3a482fc5651d3ec1be212605fe46c3efd`
    — gate **FAIL** (0/13), exit 3, as expected for a pre-burn-in
    range. Markdown table printed for #668.
- Enrollment dry-run: `scripts/m12_enroll_freeze.sh --dry-run` ran
  end-to-end in
  `/Volumes/Mini SSD/bil-m12v2-out/680/enroll/20261215T163905Z/`:
  burn-in range `2026-12-16..2026-12-14` is empty today, recorded
  `burnin_gate=FAIL_dry_run_continued` (dry-run continued by design);
  re-pin `pin.json` SHA-256
  `c6dba614f3771d5029dac179cb0011ac0c500c66b83bb20d04cd3895c9b2cbe6`
  (RFC 3161, freetsa); `check-denominator` window **identical**
  (725 = 725, no added/removed/changed — the re-pin source was the
  2026-12-14 snapshot itself); freeze `manifest.json` SHA-256
  `7c340c9c0b430eb8eee88a917f85a0dc74eb02c946d16ea0cf8a60c8dbfabc9d`,
  canonical manifest SHA-256
  `494dee6d64b4f67ec4f48d56228a26bd1a29f86ea9d6143e8391fd98b4c529a9`,
  status `dry_run_not_enrollable`, scope
  `challenger_vs_lean_controls`; module `verify` passed offline
  including the receipt (n_window 725). EPM digest: recomputation
  returned empty on this branch (the #677 live producer/final digest
  is not importable here, as the #680 module docstring states), so
  the dry run used the module's labelled candidate constant —
  recorded in `status.txt` as `module_candidate_constant_dry_run_only`.
  A non-dry run the same day was refused with exit 2 before creating
  any run directory (window gate works).

## Runbook — December 16–31, 2026

Daily (Dec 16–30), after the morning sealer/capture/lean jobs:

```bash
cd "/Volumes/Mini SSD/code/basketball-intelligence-lab"  # or the 704 worktree
PYTHONPATH=src .venv/bin/python -m bil.evaluation.m12_live_burnin day \
  --date <YESTERDAY-ET> --out-root "/Volumes/Mini SSD/bil-m12v2-out/704"
PYTHONPATH=src .venv/bin/python -m bil.evaluation.m12_live_burnin summary \
  --start 2026-12-16 --end <YESTERDAY-ET> \
  --out-root "/Volumes/Mini SSD/bil-m12v2-out/704"   # fresh out-root per posting if reused
```

Post the printed markdown table to #668. Investigate any day with
missed/absent sealer games, unverified receipts, or a lean
`blocked_*` verdict the same day — the gate is over the whole
Dec 16–30 range, and late discovery cannot be repaired retroactively
(sealed forecasts are never backfilled).

Enrollment eve (**2026-12-31 ET**, hard deadline before the first
enrolled tip **2027-01-01 17:00 ET**):

```bash
scripts/m12_enroll_freeze.sh            # non-dry; refuses outside the window
```

Do not improvise around a refusal: a burn-in gate failure, a re-pin/
freeze/verify failure, or an empty recomputed EPM digest each mean
“do not enroll; escalate to #668 with the run's `status.txt` and
logs”. In particular the enrollable freeze requires the EPM final
digest recomputed from `bil.models.epm.v2_live_2027` (PR #696
landed) — on 2026-12-15 that recomputation still returns empty here,
which is why only a dry-run freeze is producible today. After a
successful non-dry run, record the manifest/canonical SHA-256 pair
and `status.txt` SHA-256 from the run dir on #668/#680 before the
first tip; verify once more offline (`verify` in the new run's log
is that check).

## Limits and honest unknowns

- Dec 14–15 rehearsal numbers describe pre-burn-in installation
  state (sealer starts Dec 15; lean-daily job pending installation
  that night per #679), **not** Dec 16–30 burn-in performance.
- Lineup coverage on rehearsal day was 0 by construction (90-minute
  pre-tip window, checked midday); the join rule's team
  disambiguation is exercised by synthetic collision fixtures and by
  the two unique-tip market joins observed live, but a live
  same-tip lineup collision has not yet been observed.
- EPM headroom uses the evidence-recorded cumulative process peak
  RSS at the EPM attempt (`process_peak_rss_mib_at_attempt`, the
  #679 pattern), not an isolated per-arm measurement; it is reported
  “where recorded” per the issue text.
