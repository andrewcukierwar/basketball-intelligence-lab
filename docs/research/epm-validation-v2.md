# EPM v2 outer validation (#438)

[Issue #438](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/438) · Freeze [`epm-freeze-v2.json`](epm-freeze-v2.json) (ADR-0062) · [Protocol](epm-v2-protocol.md) §8–§9 · [Addendum 2](epm-v2-addendum-2.md) (SHA-256 `c4064a56…`) · Record [`epm-validation-v2.json`](epm-validation-v2.json) · Diagnostic [`epm-v2-external-diagnostic.json`](epm-v2-external-diagnostic.json)

**Evidence class: Experimental.**
- **Exposure.** 2023–25 Gold was previously inspected, including by #215, which had already favored decayed windows on Gold block cadence. 2025–26 Silver is development-exposed (ADR-0051). Neither cohort is fresh confirmatory evidence.
- **Retuning.** None. Every slice is reported, and nothing here changes the freeze (§8).

## What was run

| Step | Commit | Result |
| --- | --- | --- |
| Addendum 2 and outer export runner | `93c4ef8` | Registered before any `epm_v2` outer fit |
| Daily export, 2021–26 (`bil.models.epm.v2_outer`) | `93c4ef8` (clean worktree) | 1,051 origins × 2 arms. 4.4–5.3 min and ≤ 3.6 GiB per season. |
| Archive parity gate (2021–23) | `93c4ef8` | **0.0** at all 419 archived origins (stage 3 for `epm_v2`, stage-2 v1 column for `epm_v1_replay`) |
| Outer v1 gate | `93c4ef8` | **0.0** on all 445,204 #129 possessions in 2023–24 and 2024–25 |
| M11 run (`v2_validate shared`) | `ed03527` | M9.6 parity errors ≤ 1.4e-14. 56 s. |
| Week supplement and outer K0 | `ed03527` | Reproduces M11's MSE at gap 0.0 |
| §9 diagnostic | `ed03527` | After the report was written |
| Native reproduction (post-review, `scripts/epm_v2_native_check.py`) | `16bc9c9` | The M11 native prediction rebuilt from `epm_v2.parquet` + `heads.parquet` equals the frozen stage-3 forecasts within 2.8e-14 on 5,207 possessions (5 archived 2021–22 origins, one in the playoffs; 89 with a cold-proxy-treated player) |

**Arms.**
- `epm_v2`: the frozen configuration.
- `epm_v1_replay`: the v1 method on the same common universe.
- `ei_daily`: M11's M9.6 replay, the registered reference.

**Reference vs #129 (addendum 2 §5).** M11's `ei_daily` (the M9.6 replay) is the registered reference, but it is not bit-identical to #129's daily arrays. Measured on the 418,479 Gold keys before addendum 2 was committed, it differs on 10.2% of possessions: maximum gap 0.293, mean absolute gap 7.8e-5, and MSE 14,257.766 against 14,257.763 for #129. That 0.003 MSE gap is two orders of magnitude below every `epm_v2 − ei_daily` possession MSE contrast reported here. The record keeps it as `ei_daily_vs_129`.

**The replay matches the incumbent.** `epm_v1_replay` is within 0.01 MSE of `ei_daily` in every possession view, and identical on game metrics. So the different row universe (the #138 anti-join removes nothing after 2022) and the implementation contribute essentially nothing. The `epm_v2` contrasts below measure the frozen method change: the five-year 365-day-decay window, 4000/4000 penalties and the cold proxy.

## Regular-season possessions (MSE delta, `epm_v2 − ei_daily`)

The game- and week-cluster intervals are 95% intervals.

| View | Gold 2023–25 (418,479) | Silver 2025–26 (210,318) |
| --- | --- | --- |
| `context_matched` (primary) | −0.43 [−1.23, +0.41]; week [−1.30, +0.54] | **−2.13** [−3.11, −1.10]; week [−3.43, −0.82] |
| `context_calibrated` | **−4.48** [−5.34, −3.59]; week [−5.46, −3.53] | **−3.92** [−4.96, −2.84]; week [−5.30, −2.51] |
| `var_mse` (diagnostic) | −2.03 (14,255.99 vs 14,258.02) | −2.41 (14,282.56 vs 14,284.97) |
| `context_free` | **+0.98** [+0.18, +1.82] (worse) | **−1.34** [−2.29, −0.35] |
| Native | **−1.77** [−2.48, −1.03]; week [−2.39, −1.14] | **−2.36** [−3.33, −1.37]; week [−3.65, −1.11] |

**Level shift on Gold.** In the shared views, `epm_v2`'s mean error moves from −1.13 to −1.70 on Gold.
- This is the #403 snapshot-centering effect. The W5 roster is larger than v1's W2 roster, so the role means used for centering shift.
- It offsets the variance gain in `context_matched` and reverses it in `context_free`.
- Removing each arm's development intercept (`context_calibrated`) or the bias (`var_mse`) shows the gain.
- **Part of the calibrated gain is level.** In `context_calibrated`, bias² falls from 4.72 to 2.27 on Gold and from 7.21 to 5.70 on Silver. The level-free part of the gain is the `var_mse` difference, −2.03 on Gold and −2.41 on Silver.

**Against DARKO.** `epm_v2` beats `darko_dpm` in `context_matched`: −8.6 on Gold, −7.3 on Silver. It is worse in `context_calibrated`: +1.85 on Gold, +2.75 on Silver.

**Slices** (`context_matched`, `epm_v2 − ei_daily`, game intervals):

| Slice | Gold | Silver |
| --- | --- | --- |
| Rookie lineups | **−1.19** [−2.36, −0.06] | **−2.58** [−3.89, −1.27] |
| Established-only | +0.55 [−0.70, +1.83] | −1.46 [−2.93, +0.07] |
| Low-minute | −0.31 [−1.40, +0.80] | **−2.46** [−3.63, −1.23] |
| Traded | −0.93 [−2.49, +0.78] | **−5.31** [−7.53, −3.01] |

- **Calibrated view.** All six slices are significantly better in both cohorts, from −3.1 to −6.9.
- **Defense-only.** Significantly better in both cohorts: −2.21 on Gold, −1.04 on Silver.
- **Offense-only.** Neutral to slightly worse: +0.59 [−0.01, +1.20] on Gold, −0.09 on Silver.
- **Missing player slots.** `epm_v2` has fewer: possessions with a fallback fall from 5,308 to 4,881 on Gold and from 3,646 to 3,465 on Silver. Every remaining missing slot is a rookie.

## Playoffs (held checkpoint)

| View | Gold (26,725) | Silver (13,678) |
| --- | --- | --- |
| `context_matched` | **+8.47** [+4.85, +11.96] (worse); week [+4.12, +12.95] | **−6.99** [−10.59, −3.72] |
| `context_calibrated` | **+4.07** [+0.36, +7.70] (worse) | **−5.57** [−8.95, −2.49] |
| `var_mse` | +0.20 | −5.35 |

- **Gold playoffs.** The degradation is level, not ranking: `var_mse` is essentially equal. It is reported as a degradation and does not reverse the freeze.
- **Playoff games** (projected minutes): +0.04 margin RMSE on Gold, inconclusive, and −0.21 [−0.39, −0.02] on Silver.

## Team games (regular season, shared walk-forward pre-2023 heads)

| Slot | Gold margin RMSE (`ei_daily` → `epm_v2`) | Δ [game] [week] | Δ log loss | Silver margin RMSE | Δ [game] |
| --- | --- | --- | --- | --- | --- |
| Projected minutes | 14.086 → 14.021 | **−0.066** [−0.098, −0.035] [−0.101, −0.030] | −0.0024 | 14.753 → 14.662 | **−0.091** [−0.135, −0.050] |
| Actual (oracle) | 14.006 → 13.932 | **−0.074** [−0.108, −0.040] | −0.0036 | 14.579 → 14.472 | **−0.106** [−0.156, −0.061] |
| Actual, established | 14.080 → 14.004 | **−0.076** [−0.111, −0.042] | −0.0032 | 14.592 → 14.477 | **−0.115** [−0.165, −0.070] |

- **Brier.** Brier falls in every regular slot; for example, Gold projected goes from 0.2104 to 0.2093.
- **Calibration slope.** It is essentially unchanged. Gold projected goes from 1.228 to 1.216, and Silver projected from 1.203 to 1.212.
- **Log-loss intervals.** They exclude 0 in every regular slot.
- **Win accuracy falls** in five of six regular slots, for example Gold projected from 0.669 to 0.666 and Silver projected from 0.679 to 0.676. Silver actual rises, from 0.688 to 0.691. Accuracy thresholds probabilities at 0.5, so it is a coarse measure, but the drop is reported.

## Player-level diagnostics

- **Opening K0.** Surrogates on 2023–24, 2024–25 and 2025–26 cover 1,413 player-seasons and 648 players. Centered total RMSE goes from 2.085 to 2.067, a change of **−0.017** [−0.036, −0.0004].
- **Season-end ratings against next-season independent RAPM.**
  - Pearson r is higher: total 0.438 vs 0.423 for 2023, and 0.436 vs 0.422 for 2024.
  - RMSE is also higher: 1.83 vs 1.67 for 2023, and 1.89 vs 1.75 for 2024. The lighter 4000/4000 penalties spread the ratings more.
- **Year-to-year stability is worse.** Total r is 0.791 vs 0.818 for 2024 and 0.690 vs 0.768 for 2025. For 2025 it is lower on every side (offense 0.684 vs 0.752, defense 0.707 vs 0.724); for 2024 only defense improves (0.745 vs 0.735). The cohorts differ: `epm_v2`'s larger W5 roster gives 926 and 970 players, against 600 and 636 for `ei_daily`.

## Post-freeze external diagnostic (§9, descriptive only)

The comparison is with the pinned #225 2024–25 Expected EPM capture. The cohort is the 482 players matched in every table with EI window possessions of at least 1,000. The EPM snapshot is as of 2025-06-22, and the BIL snapshots are as of 2025-07-01.

| Table | Offense r | Defense r | Total r | Total ρ | Total RMSE | Total bias | Top-25 / top-50 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Original EI v1 (#36) | 0.888 | 0.842 | 0.874 | 0.852 | 1.31 | +0.74 | 76% / 68% |
| `epm_v1_replay` | 0.888 | 0.842 | 0.874 | 0.852 | 1.31 | +0.74 | 76% / 68% |
| `epm_v2` | 0.897 | 0.862 | 0.884 | 0.864 | 1.29 | +0.78 | 80% / 74% |

`epm_v2` agrees slightly more with EPM's expected ratings, consistent with EPM's own documented decay. This selected and tuned nothing (ADR-0001).

## Disclosures

- **Addendum 2 status wording.** The addendum says neither pre-addendum step computed a v2 value. Step 1 did fit both arms at the Silver 1 October origin, outcome-free, with nothing revealed or scored. The addendum is hash-pinned, so the wording is corrected here rather than there.

## Verdict

- **Gains.** On regular-season outcomes, `epm_v2` improves on `ei_daily` in:
  - team-game margin RMSE, log loss and Brier, in both cohorts and every minutes view;
  - native and calibrated possession MSE, and `var_mse`;
  - opening K0.
- **Weaknesses.**
  - Win accuracy is worse in five of six regular slots, and year-to-year rating stability is worse.
  - The primary Gold `context_matched` delta is inconclusive, −0.43.
  - Gold `context_free` and Gold playoffs are worse in the shared views, driven by a centering level shift (#403), not by ranking.
- **Silver.** Every possession view is better, including playoffs, and every game RMSE view.

The freeze stands. For #348, the `context_calibrated` and native views and the game tables are the fairer cross-model readings for `epm_v2`, as ADR-0058 already notes for models with different roster sizes.

## M11 export for #348

- **Location.** `data/processed/epm_v2/outer-v1/combined/` (private).
- **Files.**
  - `epm_v2.parquet`: canonical, `config_hash` `0745cf52e51fe10e1a032d817665566bbd438c74939c241c3ec08e25f457b633`;
  - `epm_v1_replay.parquet`;
  - `heads.parquet`;
  - `index.json`, SHA-256 in the record.
- **Loading for #348.**
  - Plain loading (`m11_run --adapter epm_v2 <parquet> <hash>`) behaves like BPM and PIPM: cold value 0 and no native view.
  - `bil.models.epm.v2_validate.native_heads` adds the native head and the cold-proxy replacement value, as this run did.
- **`ei_daily` parity.** Intact: M11's native EI parity error is 0.0 in both cohorts.
