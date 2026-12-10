# Agent run: Issue #490 historical continuity (20-agent implementation swarm + 3 reviewers = 23 agents)

- **Date:** 2026-12-10
- **Status:** Independent review complete (D1 approve-with-notes, D2 pass, D3 sound-with-fixes applied). Ready to push/PR; merge only on the exact reviewed commit after fixes (docs-only remediation commit is re-checked by D3).
- **Related issues:** #490 (inputs: #162, #163, #99, #53; policy: ADR-0022, ADR-0045, ADR-0047, ADR-0051; synergy #484 deferred)
- **Branch / commit / PR:** `codex/issue-490-historical-continuity` in worktree `/Volumes/Mini SSD/code/bil-wt-490` (off `origin/main@f5b7e6a`; commits `fdb10e4`, `d8da442`, `6921052`, `0cfa437`, `9f6701c`, + docs commit). PR: TBD-LEAD after review. Main checkout (#486/#488 untracked work) untouched.

## Objective and authorized scope

Close #490's five historical discontinuity holes without relaxing `gold`: (AC1) regular-season-only canonical row sets for 2002–03, 2003–04, 2011–12, 2013–14 under ADR-0045; (AC2) bounded deterministic audit of the 12 quarantined playoff games; (AC3) bounded 2017–18 test of the 3 V3 foul subtypes + `v3r4` against the ADR-0051 silver floor; (AC4) gold/frozen pins byte-identical. Swarm instruction: 20 agents, separate worktree. Plan: `docs/agent-runs/2026-12-10-issue-490-plan.md`.

## Work completed

**Phase 1 — 10 read-only investigators (A1–A10).** A1: no regular-only artifact exists (loader filter only). A2/A10: all gold-16 + #490 manifests and 64 pinned artifacts match; Bill Mill 2003/04/2012/2014 partitions undownloaded locally. A3: 0/12 playoff games recoverable by any landed mechanism at `f5b7e6a`; 6 B* candidates need an unlanded vocab-complete `v3v2`. A4: Bentes recomputes score+PM exact on all 12 (minutes ≤2.3s). A5: foul codes deterministic 100% modal in 2016–17+2017–18 — `(6,27)/(6,29)/(6,5)`, 3,491 joins. A6: `v3r4` raises on pre-liveData seasons (`pilot.py` guard); foul-mapped ceiling 92.1% regular < 95% silver. A7: stint-split inputs ready but emission deferred (would pin superseded rows, leak playoffs). A8: regular-only unresolved 0.024–0.037% (denominator = all statuses in regular accepted games); silver gate semantics. A9: conventions (wrapper/RULE_TYPES pattern, `uv run --extra dev --extra pilot`, mypy strict, pilot manifest shape).

**Phase 2 — 6 implementers/reviewers (B1–B6).** B1 `src/bil/data/regular_rows.py` + tests (post-hoc derivation). B2 `src/bil/models/rapm/continuous_inputs.py` + tests (registration asserts regular-only; recomputes fields on derived sets). B3: 15 pre-2020 pairs learned season-wide at 100% modal (incl. 3 fouls) → `RULE_TYPES` only, frozen `ACTION_TYPES` untouched; five n≤7 pairs flagged. B4: `v3r4` no-liveData fallback (`live_path=None` → native fallback; live path byte-identical). B5 (read-only): contract review found 2 blockers (`evidence_tier`, `pilot_input_tables`) + registration traps; amendments sent to B1/B2 mid-flight and folded in. B6: research doc + this handoff drafts.

**Phase 3 — 4 runners (C1, C2, C3a, C3b), code `0cfa437`.** C1: AC1 artifacts built for 4 seasons (731,027 added regular rows), registration pinned `1f3e24f2…`, both cohorts verify, pilots 26/26 ×4. C2: playoff trial — `v2` 0/12, vocab-complete `v3v2` 0/12 (no `v3_unmapped_action` remains; same downstream reasons); controls 7/8 accepted. C3a: 2017–18 `v3v2` 1,054/1,230 (85.69%), unresolved reg 0.262%, 26/26, C1 99.994%/C2 99.990%. C3b: 2017–18 `v3r4` 947/1,230 (76.99%), unresolved reg 0.255%, 27/27, C1 99.994%/C2 99.990%. Both arms FAIL silver on coverage + unresolved → falsification confirmed, 2017–18 stays excluded.

**Lead integration.** 3 code commits + registration pin commit; research doc TBDs filled from runner outputs (`docs/research/issue-490-historical-continuity.md`); full targeted suite, ruff, mypy run by lead (below).

## Key decisions and discoveries

- AC1 derivation is post-hoc filtering of pinned `issue-162-rows-v1` (never inside `build_rows`/`GAMES` — identity checks assume the full ledger). Loader asserts, never filters.
- Foul/pre-2020 vocabulary goes in `RULE_TYPES`, not frozen `ACTION_TYPES`/version string; pairs absent ≥2018–19, so validated seasons provably unaffected. Exact codes are load-bearing (FT typing, inbound-FT logic) — no lossy renames.
- `v3r4` genuinely could not run pre-2020 before B4; the fallback reuses the existing native path. `v3`/`v3heave`/`v3heavefb` guards unchanged.
- AC2 B* hypothesis falsified as a recovery mechanism: vocabulary gate cleared, downstream hard checks (plus-minus, reorder, starters, ownership) still fail 12/12. No recovered cohort recorded; canonical eligibility unchanged.
- AC3: mapping roughly doubles `v3v2` acceptance vs #163 (43.8%→85.69%) but unresolved rate unchanged (~0.26%); 79 masked failures surfaced below the naive ceiling. Binding constraint is accepted-game possession defects (#163 §6 second work package), not vocabulary.
- Stint-split (#484 synergy) documented, emission deferred to a stint-split-only registry patch (never edit the SHA-pinned expanded cohort).

## Verification performed

| Check | Actual result |
| --- | --- |
| Targeted pytest (regular rows/inputs, vocab, v3 events/slots/native/r4/heave, inventory) | 85 passed, 1 skipped (pre-pin), lead-run |
| `ruff check .` / `ruff format --check .` / `mypy src` | Clean (873 files formatted; 234 src files) |
| AC1: pilot checks ×4; `continuous_inputs verify` both cohorts; derived distinct-season_type + score-join audits | 26/26 ×4; pass (3,893,096 / 3,704,862 rows); playoff rows 0 |
| AC2: 24 single-game trials + 8 controls at `0cfa437` | 0/12 both configs; controls 7/8 accepted 27/27 |
| AC3: 2 full builds + pilot check + rapm_rows + season_quality + flopping + C1/C2 | v3v2 85.69%/0.262%/26-26; v3r4 76.99%/0.255%/27-27; C1 ≥99.99%, C2 ≥99.989% both arms |
| AC4: full-value shasum compare, 8 manifests | All match pins; registration JSONs unmodified |
| Full test suite (`uv run pytest -q`) | 1573 passed, 3 skipped (132s) at code `9f6701c`; docs commit adds no code |
| Independent review (D1 code, D2 recomputation, D3 claims) | D1 APPROVE-WITH-NOTES (no blockers); D2 PASS (4 doc typos, fixed); D3 SOUND-WITH-FIXES (textual F1–F10, fixed in remediation commit) |

## Blockers and remaining risks

- None blocking AC1/AC4. AC2/AC3 are negative results by design (falsification), documented with exact numbers.
- Five `RULE_TYPES` pairs rest on ≤7 joined events (100% modal but thin); inert ≥2018–19. Reviewer may recommend trimming — lead decision recorded in review thread.
- `v3_home_undetermined` blocks a previously accepted control game too (`0020300001`); a box-home fallback is a separate follow-up, not attempted in this bounded trial.
- Bill Mill 2003/2004/2012/2014 partitions still undownloaded; #162 aggregates for those years relied on as documented, Bentes independently recomputed.
- 2017–18 is development-exposed; all AC3 evidence is recovery evidence, never out-of-sample validation.

## Next actions

1. D3 focused re-check of the remediation-edited lines only (F1–F10 + D2 typos); D1/D2 verdicts stand (docs-only remediation).
2. Push branch, open PR linked to #490, merge only after review + CI green (per AGENTS.md autonomous-merge gates: exact reviewed commit, acceptance criteria met).
3. Follow-ups (separate issues, not #490 scope): stint-split emission for the continuous cohort; `v3_home_undetermined` box-home fallback; 2017–18 accepted-game unresolved-possessions work package if silver is ever re-attempted; D1 notes N1–N4 (derivation-check literal ordering, permissive source-manifest edges, `_assert_regular_only` game-rec/score extension, `_check_record` empty-dict vacuity) + test gaps — none affect shipped artifacts.
