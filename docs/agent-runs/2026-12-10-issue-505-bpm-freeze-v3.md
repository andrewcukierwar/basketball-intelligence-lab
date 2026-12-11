# Agent run: #505 BPM freeze rebind (v3) and M11 freeze consistency

- **Date:** 2026-12-10
- **Status:** Awaiting review (Draft PR; do not merge)
- **Related issues:** #505 (parent #491/PR #503, #47/M11)
- **Branch / commit / PR:** `fix/505-freeze-consistency` / Draft PR linked from #505

## Objective and authorized scope

Repair the freeze breakage left by PR #503's `pilot_sources.py` change: mechanically rebind
`bpm-freeze-v2` to a v3 (ADR-0070 pattern), reconcile `m11_v1.FREEZES` with the live EPM/BPM
freeze pointers, verify every active freeze at HEAD, and add a live-HEAD regression test.
Constraints: no frozen model results, configs or evaluation artifacts altered; one issue = one PR.

## Work completed

- `src/bil/models/bpm/validation.py`: `VERSION`/`FREEZE` → `bpm-freeze-v3`; `record()` emits the
  updated `supersedes`, a new `mechanical_rebind` disclosure, and the corrected `spec_amendment`
  (the bpm-validation.md erratum, reworded at this freeze as promised).
- `docs/research/bpm-freeze-v3.json` (new): copy of v2 differing only in `version`, `supersedes`,
  `spec_amendment`, `mechanical_rebind` (added) and two `code_sha256` entries —
  `src/bil/data/pilot_sources.py` and `src/bil/models/bpm/validation.py` itself (the validator is
  in its own closure, so the freeze was generated after the edits).
- `src/bil/evaluation/m11_v1.py`: `FREEZES["epm_v2"]` → `epm-freeze-v3.json`,
  `FREEZES["bpm_bpm2"]` → `bpm-freeze-v3.json`; BPM cold prior now read from the bound
  `bpm_validation.FREEZE` (value unchanged, `[-1.7, -0.3]`).
- Tests: historical v2 test now reads `bpm-freeze-v2.json` by explicit path against `eef948c`
  (pattern preserved); new live-HEAD v3 test (code hashes == tree, repo input hashes, and the
  v2→v3 delta restricted to the claimed keys); new `m11_v1` pointer/manifest-consistency test.
- Docs: ADR-0071 (mechanical rebind + active-freeze audit + historical-drift register),
  `bpm-validation.md` erratum resolved / HEAD defaults updated, stale script docstring.

## Key decisions and discoveries

- Chose the ADR-0070 mechanical rebind over a `PIPM_HARNESS_DRIFT`-style allowlist in
  `bpm/validation.py`: the validator is inside its own hashed closure, so a self-exemption would
  permanently weaken it, and BPM's own `score`/`shared` would still refuse at HEAD.
- Consequence disclosed in ADR-0071 and `mechanical_rebind`: BPM's freeze digest is the freeze
  file's SHA-256, so existing private v2 exports fail the digest gate until re-exported under v3.
  Exported ratings are unchanged (same build, config, cold prior); no result is altered.
- Active freezes at HEAD now all verify with 0 mismatches (`bpm-freeze-v3`, `epm-freeze-v3`,
  `lebron-freeze-v2`, `openrapm-freeze-v3`). `pipm-freeze-v1` drift is exactly the ADR-0058
  allowlist; `xpm-freeze-v2` (historical per ADR-0063/#465) and `arc-loki-freeze-v2`
  (replay-only) are documented in ADR-0071 rather than rescored.
- The committed `m11-v1-freeze.json` manifest stays the historical record of its run; regenerating
  it / rerunning the M11 benchmark is separate private-data scoring work (it was already
  un-runnable at HEAD due to src drift since its `code_commit`).

## Verification performed

| Check | Actual result |
| --- | --- |
| `ruff check .` | Pass |
| `ruff format --check .` | Pass |
| `mypy src` | Pass (242 files) |
| `pytest -q` (full) | Pass — 1626 passed, 4 skipped (local; `PYTHONPATH=src`, worktree) |
| Freeze audit script (all `*freeze*.json` at HEAD) | Active freezes 0 mismatches; historical/allowed drift as in ADR-0071 |
| Independent review (fresh context, exact diff) | APPROVE-WITH-NOTES, no blockers; notes 1/3/5 applied (docstring, ADR citation, tmp filename) |
| CI (Draft PR) | Pending at commit time; see PR checks |

## Blockers and remaining risks

- None blocking. Private BPM exports under v2 need a re-export under v3 before `report`/M11 reruns
  (disclosed). CI in the shallow checkout skips the historical commit-pin tests by design
  (`_has_commit` guard); the new live tests have no such guard.

## Next actions

- Maintainer review of the Draft PR. Do not merge without separate authorization (per tasking).
- After merge: future BPM score/export runs bind v3; re-export private BPM snapshots under v3
  before any M11 v1 manifest regeneration.
