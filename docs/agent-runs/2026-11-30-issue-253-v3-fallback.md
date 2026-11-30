# Agent run: diagnose the V3-native fallback rejections and bound a liveData-free route

- **Date:** 2026-11-30
- **Status:** Independent review blockers fixed; awaiting focused re-review before PR merge
- **Related issues:** #253 (follows #214, #191; ADR-0048)
- **Branch / commit / PR:** `claude/issue-253-v3-fallback-diagnosis` merged with `main` (`7cc6412`). Commits:
  - `b79bfe1`: diagnosis;
  - `d4f80ec`: round-1 review fixes to the script and tests; `run4` was built from it;
  - `45abca3`: round-1 note, handoff and report aggregation;
  - `e0c33c9`: merge `main`;
  - independent-review blocker fixes (`open_jump_games` symmetric diff + `existing_unresolved`, §4 minutes count, tests, regenerated `report` from `run4`).

## Objective and authorized scope

- **Goal.** Explain why the frozen `v3-native-1` + D3 fallback rejects 13–16% of exposed games without liveData. Then estimate liveData-free recovery, rank bounded repairs, name repairs that weaken a limit, and draft a child issue with a ceiling.
- **Falsification.** If the ceiling is below 97%, report the V3-only route as not viable.
- **Constraints.** Exposed seasons only. No NBA hosts. No change to frozen adapters, protocols, limits, verdicts or ADRs.

## Work completed

- **[`scripts/v3_fallback_diagnosis.py`](../../scripts/v3_fallback_diagnosis.py).** Subcommands:
  - `build` (forced fallback, or `--reference`) and `classify`;
  - `simulate` (with `--trial 0|1`), `trials` and `compare`;
  - `bentes` (C2 measurement on the material games) and `report`.

  `build` and `simulate` record `--code-commit` in each manifest. `with_repairs` raises when a game has no precomputed repairs or its actions were not loaded through the patch.
- **[`tests/test_v3_fallback_diagnosis.py`](../../tests/test_v3_fallback_diagnosis.py)** (30 tests). Added in round 1:
  - J1, J2 and J3, S2 and S4;
  - `evaluate_jumps` and `_check`;
  - `load_reference` team recovery from `raw_actor_id`;
  - `stage_counts`, `rule_families`, `weakening_candidates` and `mark_unresolved`;
  - patch restoration after an exception;
  - loud repair misses.
- **[`docs/research/v3-fallback-failure-diagnosis.md`](../research/v3-fallback-failure-diagnosis.md)**, rewritten against run4.
- **[`docs/research/v3-fallback-failure-diagnosis-counts.json`](../research/v3-fallback-failure-diagnosis-counts.json)**, written by `report` from run4. It now also carries:
  - rule families and per-rule slot agreement;
  - weakening-candidate counts;
  - material-game possession differences and the mark-unresolved projection;
  - Bentes results;
  - the games the rules accept that liveData rejects;
  - the manifest commits.

## Key decisions and discoveries

- **Verdict (Experimental).** Not viable under non-weakening repairs that keep liveData and C2 independent. With every bounded rule plus the immaterial games, the ceiling is:
  - 96.5% in the 2024–25 regular season (7 short);
  - 95.1% in the 2023–24 playoffs (2 short);
  - 95.2% in the 2024–25 playoffs (2 short).

  Material games exceed every shortfall, so only a corroborating feed deciding them would flip the verdict.
- **2025–26 playoffs pass at exactly 83 of 83 (Experimental).** That includes 0042500404, which the liveData build rejects. Six accepted games in all are rejected by the liveData build and inflate the ceiling.
- **Mark-unresolved option (Experimental).** Material games differ only in possession ownership, 1–4 possessions each (109 total plus 6 untouched pre-existing unresolved possessions), with no stint differences. Marking affected possessions unresolved keeps:
  - 2023–24 playoffs within 0.1% when taking the 2 needed games (0.093%; accepting all 3 reaches 0.105%);
  - 2024–25 regular within 0.1% (0.059%).

  It breaks the limit in the 2024–25 playoffs (0.120%). So it flips two of the three short stages, not all three as the review expected. It is the accepted-game form of the rejected rule D2. It is excluded and named as a maintainer option.
- **Bentes (Experimental, 2023–25 only).** It names a recoverer for 1 of 29 open slots. Its offense label agrees with liveData on 16 of 29. Counting only agreeing decisions, two short stages still fail. As an input it would make R6 circular, so this is a maintainer decision. The 2025–26 Bentes files (evaluation directory) were not read.
- **Development labelling (Original).**
  - The 99% bar was set after the rates were seen.
  - Where E3/E6 actually fill slots, they agree on 63 of 64 (98.4%), indistinguishable from the rejected E2 (98.3%).
  - J3 fired on 0 slots.
  - J4 alone recovers 3 games once D3, which is frozen, is not counted as a family.
- **Run4 reproduces run3 (Experimental).** Every stage count, taxonomy, slot, blocker, agreement, trial and comparison count is identical.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | Pass: 734 passed, 3 skipped |
| `uv run ruff check .` | Pass |
| `uv run ruff format --check .` | Pass |
| `uv run mypy src` | Pass: no issues in 90 files. Under `mypy --strict` the script reports only two `attr-defined` errors, for the attributes it patches. |
| Full rerun into `data/interim/v3-fallback-diagnosis-2026-11-30/run4/` from `d4f80ec` | Completed. Every manifest records `d4f80ec2…`. |
| run4 against run3 | No count changed |
| `report` run twice from run4 | Byte-identical JSON |

## Blockers and remaining risks

- **Re-review.** The round 1 findings are addressed and need a focused re-review.
- **Small untraced differences.** Forced-fallback acceptance is 1 and 4 games above protocol §2. The D3 denominator differs by 83. Neither changes the verdict.
- **Simulation deviations.** J3 would insert `min(feasible)`, and F2 is simulated by rewriting `subType`. A real adapter could differ.
- **Data under `data/` is not committed.** `run4/` is current. `run3/`, `run2/` and the top-level files are superseded and were not deleted.

## Next actions

- Focused re-review of the round 1 fixes.
- The lead decides whether to file the §6 child issue: a separately registered fallback path under ADR-0048, not a qualification route.
- Maintainer decisions, if wanted: Bentes as input (R6 circularity), the mark-unresolved option and the immaterial-games acceptance.
- Keep Stage R waiting for Shufinskiy liveData.
