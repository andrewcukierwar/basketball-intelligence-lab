# Agent run: LEBRON v2 follow-ups (#395)

- **Date:** 2026-12-08
- **Status:** Awaiting review
- **Related issues:** #392, #394, #395
- **Branch / commit / PR:** `claude/issue-395-lebron-v2-followups`. Box-prior flag `771fb66` (the v5 build; the flag is reverted at HEAD); preregistration and runner `d4c451d` (both checks ran here); results `a13183f`; review fixes in the following commit.

## Objective and authorized scope

The maintainer asked for #395. It had three items:
1. a `2026` early-season level
2. a smoothing-only box-prior candidate
3. an explicit manifest pin for the hard-role box prior

The constraints:
- selection on development data before 2023-07-01 only
- no tuning on EPM or LEBRON outputs
- any change needs a new versioned freeze, with v2 the reference until then

## Work completed

- **`box_prior.py --smoothing-only`:** #392's early-season padding without the ridge change. Added in `771fb66`, then reverted at HEAD because `bpm-freeze-v2.json` hashes `box_prior.py` (see below). Built at `771fb66` as `data/processed/lebron-box-prior-v5-smoothing-only`, manifest sha256 `adb92c499ac9b440b0a51c03942e9a49f35090f4e1bc084eb2bd41362bff04e5`.
- **New `lebron/followups.py`:**
  - `level`: candidate `2026` levels over v2's harness, with the preregistered selection and rule
  - `prior`: `rapm.compare_priors` with the code commit and hashes
  - It imports the frozen modules and does not edit them. Its `CODE` list hashes `box_prior.py` as of `d4c451d`, the version with the flag.
- **Docs:**
  - [`docs/research/lebron-v2-followups.md`](../research/lebron-v2-followups.md): the preregistration, committed in `d4c451d` before either check ran, and the results
  - results: `lebron-level-check-v1.json`, `lebron-box-prior-v5-check.json`
  - pointers in `lebron-box-prior.md` and `lebron-validation-v2.md`
- **Tests:** `tests/test_lebron_followups.py`. The `test_lebron_box_prior.py` exclusivity case was reverted with the flag.

## Key decisions and discoveries

- **v2 stays valid at HEAD.** `rapm.py`, `validation.py`, `luck.py` and `roles.py` are untouched. They are hashed by `lebron-freeze-v2.json`, and `m11_replay.export_lebron` runs `check_freeze` at HEAD. Editing them would break M11's LEBRON replay. My first assumption, that `box_prior.py` was free to edit, was wrong. `bpm-freeze-v2.json` hashes it, through `pipm.rating`, so the review caught BPM v2 refusing at HEAD. The flag is reverted, and BPM v2 and LEBRON v2 both show no drift at HEAD.
- **Item 3 is deferred to the v3 freeze.** The pin changes `validation.py`. v2's evaluation already refuses a changed hard build through the input digests.
- **Level result.** `start:90:10000` passes: a blend from a regular-season season-start prior to the season's own decayed (90-day) mean, with k = 10,000 possessions.
  - Days 0–14 against v2: −2.07 [−3.04, −1.15] on development and −3.75 [−5.77, −1.78] on test.
  - Overall against v2: −0.16 and −0.35, both better.
  - Against v1 in days 0–14: about 0, so the regression is gone.
  - The v2 − v1 reproduction matches #392 exactly.
- **Smoothing-only result.** Not promoted. `classic` reproduces #392 exactly, as predicted (test inconclusive). `2026` is inconclusive with slightly positive point estimates.
- **Diagnostic.** Every level overshoots early-season scoring (mean residual about −0.2 to −2 per 100). Excluding playoffs alone does not help.
- **Failed step.** I first ran the build without `--smoothing-only`. That produced a v3 replica (`classic` as-of identical to v3, difference 0), which I deleted and rebuilt with the flag.

## Verification performed

| Check | Actual result |
| --- | --- |
| `pytest -q` (full) | 1,432 passed, 3 skipped (after review fixes) |
| `ruff check`, `ruff format --check`, `mypy src` | Pass |
| v2 freeze code hashes at HEAD | No drift (21 files) |
| Smoothing-only build against `--smoothed` and v3 | `classic` as-of equals `--smoothed` (max 0). `2026` off differs (0.51 against v3, 2.36 against smoothed). `2026` def equals smoothed |
| Level check | Ran at `d4c451d`, 163 s. v2 − v1 cells equal #392's |
| Prior check | Ran at `d4c451d`, 426 s. `classic` cells equal #392's |
| Independent review | Fresh Opus `Explore` reviewer (high effort) on `1731a7d..a13183f`. One blocker: the `box_prior.py` edit broke `bpm-freeze-v2` at HEAD. Fixed by reverting it. Non-blocking doc fixes applied: the "not read" wording for 2023+, the selection wording, disclosure of the test-season label, and provenance of the smoothed-build comparison. All numbers in the doc were verified against the JSONs |
| BPM v2 and LEBRON v2 freeze code hashes at HEAD after the fix | No drift |

## Blockers and remaining risks

- `followups.py` is left byte-identical to `d4c451d`, so it still matches the hash recorded in the JSONs. Its docstring still says the module "reads nothing on or after 2023-07-01"; the accurate wording is loaded but unused, as the research doc says. Its `CODE` list still hashes `box_prior.py`, so a rerun at HEAD would record the reverted file. Fix both when building v3.

- The level's selection margin is small, since the overall surface is flat. Its benefit is early-season only.
- The 2020–23 test seasons' days 0–14 v2 cells were seen (#392) before the candidates were set.
- Adopting the level changes nothing until a v3 freeze exists.

## Next actions

- **Maintainer decision.** Build LEBRON v3 with `start:90:10000` for `2026`, and decide whether M11 should use v3 or keep v2.
- A v3 needs:
  - versioned level code that keeps v2 reproducible
  - an as-of rebuild
  - a new freeze, with item 3's hard-prior pin, committed before any 2023+ scoring
  - evaluation and a v2 → v3 report
