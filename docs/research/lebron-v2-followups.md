# LEBRON v2 follow-ups: the `2026` early-season level and a smoothing-only box prior (#395)

**Status:** Experimental. Development data only (nothing on or after 2023-07-01 is read). v2 ([`lebron-freeze-v2.json`](lebron-freeze-v2.json)) stays the reference unless a candidate passes its rule below. Promotion requires a new versioned freeze, which this issue does not build.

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

Pending.
