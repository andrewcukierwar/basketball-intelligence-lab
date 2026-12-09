# LEBRON v2 follow-ups: the `2026` early-season level and a smoothing-only box prior (#395)

**Status:** Experimental. Development data only. Every season's rows are loaded, but no cutoff, scored possession or level uses anything on or after 2023-07-01 (`rapm.cutoffs`, `rapm.holdouts` and `rapm.decay` stop at `DEV_END`; a test checks that later rows change nothing). v2 ([`lebron-freeze-v2.json`](lebron-freeze-v2.json)) stays the reference unless a candidate passes its rule below. Promotion requires a new versioned freeze, which this issue does not build.

## Preregistration

This section was committed before either check ran.

Both checks reuse v2's development-fold harness (`rapm.forecast`):
- cutoffs on days 0, 1, 3, 7 and 14 of each season, then every 14 days
- every regular-season development possession scored once
- selection seasons from #381; 2020–22 as the held-out test seasons
- possession MSE with game-clustered 95% intervals (`rapm.compare`)

No LEBRON value or EPM output is read or fit.

### 1. The `2026` early-season level

**Problem.** v2's `recent:90` level makes `2026` days 0–14 worse than v1 (+2.09 on development, +3.50 on test; #392). At a season's first cutoff, `recent:90` is a decayed mean of the previous season that weights its last weeks and its playoffs most.

**Fixed arm.** The v2 arm is box prior v3, luck variant A and α = 3,000 (read from the v2 freeze). The level is an additive constant, so it changes no fit.

**Candidate levels.** All use unadjusted points (`none:asof`), as `rapm.level` does. Each has a cross-season fallback, so none is empty on a selection fold.

| Kind | Definition |
| --- | --- |
| `window`, `recent:30`, `recent:90`, `recent:365` | v2's grid, unchanged (`rapm.level`) |
| `recent_rs:h`, h ∈ {30, 90, 365} | decayed mean (half-life h days) of all earlier **regular-season** rows |
| `start:h:k`, h ∈ {90, 365}, k ∈ {10,000, 30,000, 100,000} | (W·m + k·P) / (W + k). m and W are the decayed mean and weight sum (half-life 90) of the current season's earlier regular-season rows. P is `recent_rs:h` at the season's first game day, the season-start prior. A blend that moves from P toward the season's own recent level as possessions arrive |

**Selection.** The candidate with the lowest possession MSE on the `2026` selection seasons (2014–16, 2018, 2019), as v2's level was chosen.

**Promotion rule.** Promote only if the selected candidate is not `recent:90` and, against v2 (`recent:90`):
- days 0–14: the interval lies entirely below 0 on all development folds and on the test seasons
- overall: no "worse" verdict (interval lower bound ≤ 0) on all development folds or on the test seasons

The check also reports v2 − v1 again, as a reproduction of #392's gate cells, and the candidate − v1.

### 2. Smoothing-only box prior

**Candidate.** `box_prior --smoothing-only` (`lebron-box-prior-v5-smoothing-only`). It keeps the #392 `--smoothed` build's early-season padding of per-36 pace, league GS% and centering, and nothing else. The `2026` ridge keeps its default inputs, including the shooting percentages. `lebron-classic` uses no ridge, so its columns should equal `--smoothed`'s. The check verifies this.

**Rule.** #392's rule, unchanged (`rapm.compare_priors`). Each prior gets its own (α, level) on the selection seasons. Promote only if the candidate beats v3 for both configurations, on all development folds and on the test seasons (interval below 0), and is not worse in days 0–14.

**Expected (stated before running).** `classic`'s columns are expected to match #392's, so its test cell should reproduce as inconclusive (−0.11, [−0.25, 0.04]). The candidate would then fail the rule whatever `2026` shows. The informative new cell is `2026` with smoothing and the default ridge. A `classic`-only promotion is not tested here. It would need its own rule, set before looking, and #392's `classic` test cell has already been seen.

**Provenance.** The check JSON records the code commit, the sha256 of each code file and every input digest.

### 3. Explicit pin for the hard-role box prior

`validation.py` pins `lebron-box-prior-hard-v1` only through the freeze's `inputs_sha256`. Adding a manifest constant to `validation.py` changes a frozen dependency's hash, so `check_freeze` would refuse v2 at HEAD. That would break M11's LEBRON replay (`m11_replay.export_lebron`). The pin therefore waits for the next versioned freeze. v2's evaluation already refuses any change to the hard build, because `check_freeze(frozen, ctx)` compares every input digest.

## Results

In the results, "2020–23" means the test seasons 2020–21 to 2022–23 (`rapm.TEST` = 2020, 2021, 2022), the same seasons as the preregistration's "2020–22".

Both checks ran at code commit `d4c451d` (the preregistration commit), from a clean `src/` tree. Each JSON records the commit, the code hashes and every input digest. Intervals are game-clustered 95%; negative is better.

### 1. Level: `start:90:10000` passes the rule (Experimental)

Results: [`lebron-level-check-v1.json`](lebron-level-check-v1.json). Runtime: 163 s.

**Reproduction.** v2 − v1 reproduces #392's gate cells exactly: −1.4507, +2.0869, −2.2044 and +3.4968.

**Selection.** `start:90:10000` was selected, with selection-season MSE 13,372.249 against `recent:90`'s 13,372.294. The overall surface is nearly flat: the top five candidates are within 0.07. `start:90:10000`'s margin over `recent:90` comes from days 0–14 (13,222.84 against 13,223.85). It is not the best candidate on days 0–14 alone: `start:365:10000`, `start:365:30000`, `window` and `recent:365` are lower there. Overall selection, as preregistered, chose it.

| `start:90:10000` minus | Development, all | Development, days 0–14 | Test 2020–23, all | Test, days 0–14 |
| --- | --- | --- | --- | --- |
| v2 (`recent:90`) | −0.16 [−0.30, −0.01] | **−2.07 [−3.04, −1.15]** | −0.35 [−0.68, −0.02] | **−3.75 [−5.77, −1.78]** |
| v1 | −1.61 [−1.99, −1.23] | +0.02 [−1.24, 1.24] | −2.56 [−3.25, −1.84] | −0.25 [−2.04, 1.57] |

**Decision.** Passes the preregistered rule. Days 0–14 are better than v2 on development and test. Overall is better too, though the rule only required it not to be worse. The blend removes v2's early-season regression against v1: the days 0–14 cells are now inconclusive around 0. It also keeps v2's overall gain over v1.

**Diagnostic, not used for selection.** The early-season mean residual (y − prediction, days 0–14, selection seasons) is negative for every candidate, from −0.23 to −1.98 points per 100. Every level is too high at season start, so early-season scoring runs below any backward-looking mean. Excluding playoffs alone (`recent_rs:90`) does not help: −1.60, against `recent:90`'s −1.58. The gain comes from the season-start blend, which moves to the season's own possessions within about a week (k = 10,000 is roughly 8 nights of possessions).

**Caveats.**
- The selection margin is small, and the gain sits in the early season, which is about 9% of possessions.
- The 2020–23 test seasons were held out from selection but are development data. #392's days 0–14 cells on them were seen before the candidates were set.
- Gold and Silver (2023+) were loaded with every season but not scored or used.

### 2. Smoothing-only box prior: not promoted (Experimental)

Results: [`lebron-box-prior-v5-check.json`](lebron-box-prior-v5-check.json). Runtime: 426 s.

The build is `lebron-box-prior-v5-smoothing-only`, manifest sha256 `adb92c49…f04e5`. It was built with `box_prior --smoothing-only` at commit `771fb66`. That flag was then removed from HEAD: `box_prior.py` is hashed by `bpm-freeze-v2.json`, and keeping the flag would make BPM v2's `check_freeze` refuse at HEAD. Rebuild at `771fb66`. Its descriptive output equals v3's byte for byte (sha256 `eda279…`), so the ridge is unchanged. The checks against `--smoothed` and v3 below were ad hoc DuckDB queries, recorded in the #395 handoff rather than by the check script. Its `classic` as-of columns equal `--smoothed`'s exactly. Its `2026` offense differs from both v3 and `--smoothed` (maximum 0.51 and 2.36). Its `2026` defense equals `--smoothed`'s.

| Candidate minus v3 | Development, all | Development, days 0–14 | Test 2020–23 |
| --- | --- | --- | --- |
| `classic` | −0.09 [−0.15, −0.03] | −1.02 [−1.69, −0.35] | −0.11 [−0.25, 0.04] |
| `2026` | +0.02 [−0.01, 0.05] | +0.21 [−0.07, 0.49] | +0.04 [−0.01, 0.10] |

**Decision.** Not promoted. `classic` reproduces #392 exactly, as predicted, and its test cell is inconclusive. `2026` is inconclusive everywhere, with point estimates slightly worse. Smoothing does not help `2026` even with the default ridge. v2 keeps `lebron-box-prior-v3`.

### What this means for v2

v2 remains the reference. Promoting the `2026` level needs a new versioned freeze (v3), which needs:
- a `rapm` level kind and a rebuilt as-of export
- a new validation freeze committed before any 2023+ scoring, carrying item 3's explicit hard-prior pin
- a decision on which freeze M11 uses: M11 currently pins `lebron-freeze-v2.json`

That is a separate, approval-gated step.

**Maintainer decision (2026-12-08, [ADR-0059](../DECISIONS.md)).** No v3 will be built. v2 stays the reference, including for M11. The early-season level finding is carried forward to M12 (#48) as a design note.
