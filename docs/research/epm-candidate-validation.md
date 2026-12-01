# Frozen EPM reference candidate validation (#226)

[Issue #226][issue] · [Frozen candidate manifest](epm-candidate-manifest-v1.json) · [Readiness criteria (#213)](epm-fidelity-audit-and-readiness.md) · [EXP-0032](../experiment-log.md#exp-0032--frozen-epm-reference-candidate-validation-ei-v1-daily-r1pp-frozen)

## 1. Frozen candidate specification (`ei-v1-daily-r1pp-frozen`)

Following [Issue #226][issue], only independently supported modeling changes were integrated into the frozen candidate before any new external EPM diagnostic (`#227`):

- **Adopted change:** Daily on-court and box refresh (`#129`, ADR-0038), which improved regular-season margin RMSE by `−0.142 [−0.191, −0.091]` over block cadence and eliminated the detectable gap to `team_daily`.
- **Retained incumbent core:** Frozen `#30` 5-season contiguous raw Full box SPM prior, `W2` 730-day unit-weight RAPM with two-stage rolling `home_score_time` offset and `8,000 / 8,000` penalties (`#26`/`#35`/`#36`), `#135` as-of roster with explicit SPM-intercept cold priors, `#39`/`#129` trailing box minutes, and frozen `#39` calibration.
- **Rejected / deferred components (negative & partial results preserved):**
  - Skills-trained SPM (`#148`, ADR-0043), 15-season expanded SPM (`#169`), career-decayed final RAPM (`#215`, `EXP-0026`), joint final-RAPM context (`#223`, `EXP-0027`), defensive tracking shrinkage (`#221`, `EXP-0028`), next-game Skills age/era (`#243`, `EXP-0029`; `#245`/`#246` blocked), and low-exposure deviation shrinkage / cold replacement proxy (`#218`, `EXP-0030`) all retained the frozen incumbent.
  - Historical opponent-allowed Skills context (`#239`, `EXP-0031`) passed its conditional next-game Skills gate (`−3.0358` normalized NLL, `eligible_for_240`), leaving game-agnostic Skills/SPM and EI unchanged while rotation-aware `#240` awaits `#170`.
- **Non-promotion boundary:** This freeze creates an immutable candidate manifest (`epm-candidate-manifest-v1.json`, SHA-256 `9a4a60be9bfbdf580153aac75557780b3cc38a7970c4d79f2159cb1164f8caf0`) for `#227`/`#228` evaluation only. All previously frozen `EI v1` artifacts (`#36`, `#39`, `#42`) remain immutable, and no automatic canonical promotion occurs. Zero external EPM values were read or used (ADR-0001).

## 2. Independent verification and Tier A (2023–25) matched validation

`bil.models.epm_candidate_validate.validate_candidate` verified all 7 pinned private receipts (`#36`, `#39`, `#129`, `#218`) and confirmed **exact `0.0` cross-run parity** between `#129` `ei_daily` and `#218` `incumbent` across regular-season margin RMSE, win log loss, and both seasons' possession MSE.

### Pregame team outcomes (Tier A regular season: 2,455 games; 2023–25 pooled)

| Arm | Margin RMSE | Margin MAE | Win Log Loss | Brier | Accuracy | Cal. Slope | Cal. Intercept |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **`ei_v1_daily` (candidate)** | **14.0908** | 11.0182 | **0.60822** | 0.21053 | 66.97% | **1.2521** | −0.0907 |
| `ei_v1_block` (`#39` incumbent) | 14.2329 | 11.1632 | 0.61487 | 0.21358 | 65.91% | 1.2312 | −0.0883 |
| `team_daily` (team-ridge baseline) | 14.0913 | 11.0173 | 0.60970 | 0.21131 | 65.46% | 1.1647 | −0.0830 |
| `ei_block` oracle minutes (diagnostic only) | 14.1445 | 11.0630 | 0.60603 | 0.20919 | — | 1.2991 | −0.0981 |

- **Candidate (`ei_v1_daily`) vs `team_daily` (regular season, 2,455 games):**
  - Margin RMSE delta: **`−0.0005`** (95% game CI `[−0.1000, +0.0955]`, week CI `[−0.1195, +0.1187]`) — meets G4 RMSE parity (`<= +0.05` and CI includes 0).
  - Win log loss delta: **`−0.00148`** (95% game CI `[−0.00693, +0.00399]`, week CI `[−0.00717, +0.00437]`) — meets G4 log-loss parity (`<= +0.0025` and CI includes 0).
  - **Calibration dispersion finding (G4c):** Under frozen `#39` 2019–23 calibration, `ei_v1_daily` has calibration slope **`1.2521`** (and `team_daily` `1.1647`), outside the preregistered `[0.85, 1.15]` G4(c) band (probabilities are slightly under-confident in extremes). Preserved as an explicit finding for `#228` rather than post-hoc recalibrated.
- **Playoffs (166 games, `#218`):** `ei_v1_daily` margin RMSE `16.2621` vs `team_daily` `16.1354` (`+0.1267`, week CI `[−0.1009, +0.3348]`), win log loss `0.63281` vs `0.64426` (`−0.01145`, week CI `[−0.03103, +0.00402]`).
- **Realized-lineup possessions (445,204 total; 418,479 regular / 26,725 playoffs):** Daily refresh improved pooled possession MSE over `#36` block by **`−3.1734`** (game CI `[−4.2577, −2.0978]`, week CI `[−4.5110, −1.9049]`), on top of `#36`'s `−4.59 [−5.80, −3.37]` gain over context-offset zero-prior `W2` RAPM.
- **Opening K0 player diagnostic (`#218`, 930 player-seasons / 555 unique players):** Raw total RMSE `2.1482` (`1.6607` O / `1.1765` D), centered total RMSE `2.1139`, total bias `+0.3824`.

## 3. Tier B and Tier C eligibility status (honest disclosure)

- **Tier B — Modern 2025–26 on-court backfill (`#166`):** **`UNAVAILABLE`** (blocked on V2-free possession source qualification `#133`/`#191`/`#219`). The immutable `#42` 2025–26 box-only baseline (`+0.714 [+0.494, +0.943]` RMSE vs `team_daily`, oracle minutes `−0.219`) remains archived.
- **Tier C — Prospective 2026–27 on-court forecasts (`#167`/`#226`):** **`UNAVAILABLE`** (blocked on `#167`/`#170`; `#44` box-only shadow and `#55` live availability captures are registered separately and accumulating).

## 4. Pinned provenance

- **Candidate manifest:** `docs/research/epm-candidate-manifest-v1.json` (`9a4a60be9bfbdf580153aac75557780b3cc38a7970c4d79f2159cb1164f8caf0`)
- **Validation receipt:** `data/processed/expected_impact/issue-226-v1/validation.json` (`60d41836a18022bbe29ae10aef6186353f06757bfd24185fa6446ad059b22295`)

[issue]: https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/226
