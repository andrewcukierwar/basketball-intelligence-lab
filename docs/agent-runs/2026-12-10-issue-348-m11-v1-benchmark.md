# Agent run: M11 v1 six-model benchmark (#348)

- **Date:** 2026-12-10
- **Status:** Completed. Merged in PR #480 (`9041577`). Write-up corrections from the post-merge Gemini review are tracked in #481.
- **Related issues:** #348 (parent #47), #346, #347, #403 / ADR-0058, #438 / ADR-0062, next #349
- **Branch / commit / PR:** `claude/issue-348-m11-v1-benchmark`. Runner `38e7ee5`, `daa4bb0`, `30361c0`. Freeze `c4c5ec0` (pins code commit `30361c0`; pushed before scoring). Results `b385d4f`.

## Objective and authorized scope

The maintainer asked Claude to run #348 autonomously. They attached a Gemini pre-freeze review listing what the #348 runner still needed and two open choices: the PIPM/BPM game replacement value and the arm scope. The work was bound by the maintainer's 2026-12-09 decisions on #348:
- `context_matched` stays the primary view;
- `var_mse` is co-reported;
- `context_calibrated` is secondary;
- `epm_v2` is included with its native head and cold proxy, and `ei_daily` is kept.

## Work completed

- **Runner.** `src/bil/evaluation/m11_v1.py` adds `freeze`, `shared`, `supplement` and `report`. It is a thin wrapper and does not edit `m11.py`, `m11_run.py`, `m11_inputs.py` or `m11_ratings.py`.
  - It loads `epm_v2` through `v2_validate.native_heads`.
  - It gives `pipm_classic` and `bpm_bpm2` their frozen cold prior (−1.7, −0.3), so their game replacement value is −2.0.
  - It widens `m11_run.REFERENCES` to every arm.
  - The supplement adds week-clustered and paired `var_mse` intervals and must reproduce the run's MSE within 1e-9.
- **Tests.** `tests/test_m11_v1.py` covers:
  - the `var_mse` bootstrap;
  - the PIPM drift guard;
  - the cold wrapper, which must reach game totals only and restore afterwards;
  - the EPM-heads-outside-cold composition;
  - pair order.
- **Freeze manifest.** `docs/research/m11-v1-freeze.json` has, for every arm:
  - the freeze file, its SHA, config hash and artifact digest;
  - for the rating cache, the M9.6 archive, the OpenRAPM partitions, the baseline, the protocol and context, and the parity inputs, their hashes.
- **Results.**
  - `docs/research/m11-v1-benchmark.json` is the frozen machine-readable leaderboards, head-to-head and diagnostics.
  - `docs/research/m11-v1-benchmark.md` is the write-up, with the provenance and gaps matrix.
  - ADR-0065 is in `docs/DECISIONS.md`.
- **Private outputs.** These are under `data/processed/m11/issue-348-m11-v1/` and are not committed: `m11/` (benchmark, manifest, metrics, binding), `supplement.json` and `shared.log`.

## Key decisions and discoveries

- **Game replacement −2.0 for PIPM and BPM (Gemini's decision 1).** Chosen for protocol fidelity: "use the frozen model's game replacement value". The #332 and #338 tables had used 0, a registered known deviation, and those tables had been seen. This is disclosed in the manifest and ADR-0065. Projected-minutes cold share is at most 3.1e-6 (Gold) and 0 (Silver), so the choice matters mainly in the actual-minutes views.
- **Arm scope (Gemini's decision 2).** One documented reference arm per family. `pipm_refit` and `epm_v1_replay` are excluded before scoring.
- **PIPM freeze.** `pipm-freeze-v1` fails its own `check_freeze` at HEAD because ADR-0058 changed `m11.py`, `m11_run.py` and the protocol. Its rating code and inputs are unchanged. The runner accepts exactly that drift.
- **2026–27 not admitted.** It has no cohort pin and none of the models has daily exports for it.
- **Results (Experimental).**
  - `epm_v2` leads the primary possession view in Gold and Silver.
  - On level-free `var_mse`, `darko_dpm` and `epm_v2` are tied at the top in Gold. In Silver, `epm_v2`, `darko_dpm`, `lebron` and `openrapm` are tied.
  - Correction (#481): the offense-only, defense-only and segment `var_mse` values reverse several matched-MSE readings. For example, `darko_dpm` is lowest on offense-only `var_mse`, and EPM's edge over `darko_dpm` and `ei_daily` is defensive. Against `openrapm`, `pipm_classic` and `bpm_bpm2` it is still mostly offensive. See the benchmark doc.
  - PIPM and BPM trail on `var_mse` too.
  - On team games, `bpm_bpm2` (Gold) and `openrapm` (Silver) lead, and only `bpm_bpm2` beats `team_daily` in projected Gold.
  - In playoffs, the matched view is dominated by the #403 level bias.
  - `pipm_classic` has the best next-season RAPM correlation but is the weakest player model on regular-season games.
- **Acceptance note.** Segment and role-only paired intervals are game-clustered only; week clusters cover the full-cohort matched and calibrated possession views and every game view. Adding them would need a post-scoring code change, so it is disclosed instead.

## Verification performed

| Check | Actual result |
| --- | --- |
| `ruff check .`, `ruff format --check .`, `mypy src` (strict) | Pass (230 files) |
| `pytest -q`, full suite before the freeze | 1524 passed, 4 skipped |
| `pytest tests/test_m11_v1.py` | 5 passed |
| Freeze checks at scoring | BPM v2, EPM v2 and LEBRON v2 pass. PIPM drift is limited to ADR-0058 files. The EPM index equals the #438 record. |
| M9.6 parity in `m11_run` | ≤ 1.4e-14 |
| LEBRON v2 and OpenRAPM v3 native receipts | Reproduced (harness asserts) |
| Supplement reproduces the run | Gap 0.0 regular season, ≤ 3.6e-12 playoffs |
| Cross-check against #438 | `epm_v2 − ei_daily` matched −0.43 (Gold) and −2.13 (Silver), identical to `epm-validation-v2.md` |
| Independent pre-freeze code review (fresh Opus Explore agent) | No correctness blockers. Acceptance gap fixed; focused re-review: no blockers. |
| Independent results review (fresh Opus Explore agent; every table value checked against the JSON) | All numbers matched. It found 4 wording blockers (the Silver `epm_v2 − ei_daily` sentence, the projected cold-share claim, the missing exposure note, PIPM called the weakest possession model) and minor fixes. All were fixed in the follow-up commit. |

## Blockers and remaining risks

- Both cohorts were inspected before this run. No untouched evidence exists until a prospective cohort is pinned (#349).
- The primary matched view carries per-model level bias. Read it with `var_mse` and the game heads.
- There are only about 8 playoff week clusters per season, so the playoff week intervals are unreliable.
- `check()` needs code commit `30361c0` to stay reachable. Keep the branch, or the merge commit's history, if the PR is squash-merged.

## Next actions

- Merge after independent review and green CI. Then mark #348 done and unblock #349 (M11 final: xPM, PULSE and ARC/LOKI on these keys and views, against `m11-v1-benchmark.json`).
- Optionally, preregister the ADR-0058 option 2 view (uncentered with a per-arm development intercept) for an untouched 2026–27 slice under #349.
