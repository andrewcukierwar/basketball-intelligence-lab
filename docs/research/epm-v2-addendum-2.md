# EPM v2 addendum 2: outer construction, M11 export and the post-freeze diagnostic

[Issue #438](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/438) · Amends [the EPM v2 protocol](epm-v2-protocol.md) (SHA-256 `4caacaf6d4e17309251d22681a512b931a61e012e275cb65c062f02b8cfffa31`) §7 "Outer", §8 and §9 · Follows [addendum 1](epm-v2-addendum-1.md) and the freeze [`epm-freeze-v2.json`](epm-freeze-v2.json) (SHA-256 `4321dfa9af69d3c58930824fb6123cb804c887298a8d4eb1af5e17128e85ab4a`, ADR-0062)

**Status.** This addendum was written after the freeze and before any `epm_v2` outer fit or score. It specifies only what §8 left open: how the frozen configuration is fitted on 2023–26 seasons, how its ratings reach the M11 harness, and how the outer v1 gate is run. It changes nothing frozen. Before it was written, two steps touched outer data, and neither computed a v2 value:

1. **An outcome-free plumbing load.** The 2025–26 universe below was loaded, and both arms were fitted at its 1 October origin. No outcome was revealed and nothing was scored.
2. **A v1-only check.** On the 418,479 Gold keys, M11's `ei_daily` capture (the M9.6 replay) was compared with #129's daily possession arrays. It differs on 10.2% of possessions: maximum gap 0.293, mean absolute gap 7.8e-5, and MSE 14,257.766 against 14,257.763 for #129. This read previously inspected Gold outcomes. It is disclosed here because it motivates §5.

## 1. Outer universes

The rows follow the protocol's §2 rule in every season: #161 `expanded_15` history with the #138 ownership anti-join.

| Scored season | Rows | Notes |
| --- | --- | --- |
| 2021–22, 2022–23 | The frozen development universe (`v2_inputs.SeasonUniverse`) | Unchanged |
| 2023–24, 2024–25 | #215's registered primary universe (`final-rapm-history-inputs-v1.json`) | Earlier seasons carry outcomes. The scored season starts absent. |
| 2025–26 | The 2024–25 universe plus the #166 Silver season (ADR-0051, `issue-166-silver-v1-rows`) | See below |

For 2025–26:

- **Loading.** The Silver rows are loaded outcome-free, with stream and official revisions.
- **Anti-join.** The #138 anti-join is recomputed on the Silver pilot. Its key count and digest are recorded in the run index. The 2023–24 and 2024–25 registrations exclude zero keys, and the plumbing load also found zero for Silver.
- **Outcomes.** These are read only through the outcome clock, from the pinned Silver `model_row.parquet`.

## 2. Priors

- **2023–24 and 2024–25.** The #215 registration's raw SPM (the final #35 fit) and its box snapshots, as #218 used them.
- **2025–26.**
  - The same final #35 fit, checked against the registered 2024–25 digest.
  - The 2024–25 box snapshot as the previous season.
  - The #166 Silver box logs (`issue-133-r3-v1`) as the current season, verified through the M11 Silver log pins.

Box rows enter a fit only if they are dated strictly before its origin.

## 3. Origins and the outcome clock

Each season's origins are:

- 1 October;
- every date with a possession in the universe, or a game in the season's box logs, through the last playoff game;
- a terminal 1 July origin. This is a descriptive snapshot that predicts no game.

Each origin fits on rows strictly before it. The origin's ratings are held before that day's outcomes are revealed (addendum 1, §2). The box-log dates make every M11 game day an origin, including the Cup dates.

## 4. Arms

- **`epm_v2`.** The frozen configuration: `raw × W5-H365 × (4000, 4000)` with the stage-3 cold proxy. Its export cold pair is the proxy.
- **`epm_v1_replay`.** `raw × W2 × (8000, 8000)` with the SPM cold pair, on the same rows. It is the stage-2 v1 replay, carried forward as a diagnostic. It separates the method change from the row-set and implementation differences between `epm_v2` and M11's `ei_daily`.

## 5. Gates

A failed gate stops the run.

- **Archive parity.** At every archived 2021–23 origin, the export fits must reproduce the frozen forecasts exactly, with keys equal and gap 0.0:
  - stage 3 for `epm_v2`;
  - stage 2's v1 column for `epm_v1_replay`.
- **Outer v1 gate** (protocol §7). On #129's own rows (#218's reader), the v2 fitting path at `W2`, (8000, 8000) must reproduce #129's daily possession arrays on 2023–24 and 2024–25 at gap 0.0. That path is `fit_history` → `predict_informed`, with priors loaded once and filtered per origin.
  - **Status of M11's reference.** M11's `ei_daily` stays the registered reference, because #348 uses it. Its measured difference from #129 (status item 2) is reported beside every comparison.
- **M11's own checks.** The harness's native EI, DARKO, LEBRON and OpenRAPM parity checks.

## 6. Export

Each model has one canonical M11 Parquet file covering 2021–26. The columns are `model_id`, `config_hash`, `clock_type = pregame`, `season`, `as_of_date`, `fit_through = as_of_date − 1 day`, `player_id`, `o_impact`, `d_impact` and `total_impact`.

- **Roster.** The #135 as-of roster.
- **`epm_v2`'s `config_hash`.** The freeze's configuration SHA-256.

A separate `heads.parquet` holds each origin's native head:

- the residual intercept;
- the eight context coefficients;
- the role cold pair.

These are the same fields the M9.6 replay stores for `ei_daily`. The validation run attaches them through a loader wrapper, as the xPM validation does, and does not edit the harness. In it, the game replacement value is the cold pair's sum. Loaded without the wrapper (`m11_run --adapter`), the file behaves like the BPM and PIPM exports: cold value 0 and no native view. #348 chooses which form to use.

## 7. Scoring and reporting (§8)

- **M11 run.** `m11_run.run` scores the canonical `epm_v2` and `epm_v1_replay` beside its pinned arms on 2023–25 Gold and 2025–26 Silver. It covers:
  - the `context_matched`, `context_free`, `context_calibrated` (with the `var_mse` decomposition) and native possession views;
  - regular season and playoffs;
  - projected, actual and actual-established game slots;
  - margin RMSE, log loss, Brier and calibration;
  - the rookie, established, low-minute, traded, home and away slices;
  - coverage, including missing and cold slots;
  - next-season independent RAPM and year-to-year diagnostics.
- **Week-cluster supplement.** M11 reports game-cluster possession intervals only. A supplement recomputes these with M11's own functions on the same keys and adds Monday-week clusters:
  - the regular-season `context_matched`, `context_calibrated` and native views;
  - the playoff `context_matched` view;
  - for `epm_v2 − ei_daily`, `epm_v2 − epm_v1_replay` and `epm_v1_replay − ei_daily`.

  Its `context_matched` MSEs must equal M11's within 1e-9.
- **Opening K0.** This follows the §6 recipe:
  - surrogates on each outer season's regular-season common-universe rows (2023–24, 2024–25 and 2025–26);
  - opening ratings at 1 October, with the arm's cold pair for missing players;
  - `ei_daily` at its first M11 snapshot of the season, with its replay cold pair;
  - pooled centered total RMSE differences with player-cluster intervals.
- **Primary contrast.** `epm_v2 − ei_daily`. Every slice is reported, and nothing is retuned. A degradation does not reverse the freeze (§8).

## 8. Post-freeze diagnostic (§9)

This runs only after the M11 results are written. It is a descriptive agreement with the pinned #225 2024–25 Expected EPM capture (`epm_agreement.PINS[2024]`), using the `epm_agreement` measures. It compares:

- `epm_v2` and `epm_v1_replay` at their 2025-07-01 terminal snapshots;
- the original EI snapshot pinned for that capture.

The cohort is the players matched in every table, with EI window possessions of at least 1,000. The diagnostic reads no other EPM season and can change nothing above.
