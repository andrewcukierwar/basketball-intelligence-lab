# R1++ EPM readiness audit and maintainer go/no-go review (#228)

[Issue #228][issue] · [Readiness criteria (#213)](epm-fidelity-audit-and-readiness.md) · [Candidate validation (#226)](epm-candidate-validation.md) · [External diagnostics (#227)](epm-external-diagnostics.md) · [Data quality audit (#171)](data-quality-v2-audit.md)

> **Status: COMPLETE — MAINTAINER GO/NO-GO DECISION REQUIRED BEFORE ANY R2 (`#45`/`#46`) WORK.**
> This audit evaluates the frozen `#226` candidate (`ei-v1-daily-r1pp-frozen`, manifest SHA-256 `9a4a60be...`) and all R1++ evidence against the maintainer-approved `G1`–`G6` gates ([epm-fidelity-audit-and-readiness.md](epm-fidelity-audit-and-readiness.md) §3.4). Every negative result is preserved, every unavailable gate is marked `UNAVAILABLE` (never presumed to pass), and `#45`/`#46` (R2 DARKO/LEBRON) remain strictly deferred until explicit maintainer approval.

## December 1 follow-up

The archived scorecard below records the original audit disposition. Rechecking it against the approved §3.4 rubric found that G1's strict calibration-lineage requirement fails for the frozen candidate. Its manifest pins #39, whose calibration examples precede their parent selection freeze under #136. Exact historical replay and the reported scores still stand. G2 met the local compute subcheck and still needs the registered 95% prospective receipt coverage, missed-origin reconciliation, and admitted on-court source. G4 applies to Tiers B and C under the registered rubric. The Tier A slope of 1.2521 is a development result outside the same band and cannot clear those tiers. The slope indicates compressed win-probability logits. The separate residual scale can be measured in margin units.

[Calibration attribution](epm-calibration-attribution.md) reproduces the existing #129 chronological comparison without fitting a new head. [#283](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/283) tracks exact-parent calibration and separate prospective validation. [#282](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/282) tracks roster and movement qualification for #170. The readiness thresholds, frozen candidate and original study dispositions remain as registered.

---

## 1. Executive scorecard (`G1`–`G6`)

| Gate | Scope | Finding | Quantitative basis & remaining gap |
| --- | --- | --- | --- |
| **G1 — Correctness, leakage & reproducibility** | Code, receipts, ADR-0001, CI (`#171`, `#226`, `#227`) | **`PASS`** | Zero temporal leakage across all poisoning tests; strict ADR-0001 isolation verified by permanent AST guard (`tests/test_audit_checkpoint2_lineage.py`); exact `0.0` cross-run parity across all 7 pinned private receipts (`#36`, `#39`, `#129`, `#218`); all 15+ private SHA-256 receipts verified; CI (`pytest`, `ruff`, `mypy`) green on `main` (`5fecc79`). |
| **G2 — Modern data & daily operational reliability** | M8 pipeline (`#43`, `#44`, `#55`, `#133`/`#167`) | **`PASS` (local compute) / `UNAVAILABLE` (live on-court)** | Local `#43` daily refresh runs in `3.9 s` at `1.8 GiB` RSS (well under `≤ 60 s` / `≤ 4 GiB`), and `#255`/`#256` `launchd` jobs are running cleanly. However, no V2-free modern possession source has passed the `≥ 97%` gate (`#253` proved V3-only fallback caps at `95.1%–96.5%`; `#219` latency monitor runs through `2026-12-13` UTC and Stage R awaits Shufinskiy `liveData`). |
| **G3 — Independent player & possession validity** | Tier A (2023–25) & Tier B (`#166`) | **`PASS` (Tier A) / `UNAVAILABLE` (Tier B)** | `ei-v1-daily` beats `#36` block possessions by `−3.1734 [−4.5110, −1.9049]` pooled MSE (445,204 possessions) on top of `#36`'s `−4.59 [−5.80, −3.37]` gain over zero-prior `W2` RAPM, with zero degradation vs. incumbent. Tier B (`#166` 2025–26) is `UNAVAILABLE`. |
| **G4 — Independent pregame team competitiveness** | Tier A (2023–25), Tier B (`#166`), Tier C (`#167`/`#44`) | **`PARTIAL / FAIL` on G4(c) calibration slope (Tier A); `UNAVAILABLE` (Tier B & C)** | On Tier A (2,455 regular games), `ei-v1-daily` meets G4(a–b) vs. `team_daily`: RMSE `−0.0005` (week CI `[−0.1195, +0.1187]`), log loss `−0.00148` (week CI `[−0.00717, +0.00437]`), clearly beating `hca`. **However, G4(c) fails under frozen `#39` calibration:** `ei-v1-daily` calibration slope is **`1.2521`** (outside `[0.85, 1.15]`; `team_daily` is `1.1647`). Tier B (`#166`) and Tier C (`#167`) remain `UNAVAILABLE` (`#42` stale box-only failed at `+0.714` RMSE). |
| **G5 — Prospective evidence minimum** | Tier C (`≥ 300` verified pre-tip games across `≥ 8` weeks) | **`UNAVAILABLE`** | Live `#44` box-only shadow and `#55` injury captures are accumulating; fewer than 300 verified prospective games exist, and on-court prospective receipts await `#167`. |
| **G6 — External EPM diagnostic (`NON-GATING`)** | `#227` (post-freeze, governed by `#225`) | **`REPORTED` (ratings) / `UNAVAILABLE` (game head-to-head)** | Like-for-like 2024–25 Expected EPM (`n = 482`, `>= 1,000` poss): total `r = 0.874 [0.847, 0.897]` (`0.888` O / `0.842` D), `ρ = 0.852`, RMSE `1.312`, bias `+0.742`, top-25/50 `76%`/`68%`, on-court defense gain `+0.257 [+0.201, +0.318]`; high-usage `FGA/36 >= 16` reached `r = 0.932` (`−0.209` bias). Game-forecast head-to-head is `UNAVAILABLE` (zero permitted contemporaneous EPM game-prediction captures). |

---

## 2. Consolidated R1++ modeling verdict ledger (game-agnostic vs. game-optimized)

All unblocked R1++ modeling studies are now closed, independently reviewed, and preserved with exact receipts:

### Game-agnostic player ratings (`Expected Impact` & `Estimated Skills` / `SPM`)

| Issue / EXP | Hypothesis tested | Primary result | Mechanical verdict |
| --- | --- | --- | --- |
| `#129` (ADR-0038) | Daily on-court + box refresh vs. block cadence | Regular margin RMSE `−0.142 [−0.191, −0.091]`; possession MSE `−3.1734` | **Adopted** into `ei-v1-daily-r1pp-frozen` |
| `#148` (ADR-0043) | Chronological Skills-trained SPM prior | Regular possession MSE `−0.561 [−1.520, +0.331]` (crossed 0) | **Retain raw-box SPM** |
| `#169` | 15-season expanded SPM targets | Daily margin RMSE `−0.0037`; K0 total RMSE `+0.059` | **Retain 5-season `#30` SPM** |
| `#215` (`EXP-0026`) | Career-decayed final RAPM (`CAREER-H365`) vs. `W2` | Beat `W5-H365` by only `−0.050` (failed `1.0` gate); playoffs `+0.107` RMSE | **Retain fixed `W2` (730d)** |
| `#223` (`EXP-0027`) | Joint final-RAPM context vs. two-stage rolling offset | Possession MSE `+0.063`; K0 total RMSE `+0.0122` (CI > 0) | **Retain rolling offset** |
| `#221` (`EXP-0028`) | Exposure-shrunk defensive tracking SPM | Defense K0 RMSE `+0.0794` vs. box (upper CI > `+0.05` margin) | **Retain box-only defense** |
| `#243` (`EXP-0029`, `#222`) | Next-game Skills age & league-era adjustments | Era NLL `−0.000012` (missed `0.001` practical scale) | **Retain frozen `#125` Skills** (`#245`/`#246` blocked) |
| `#218` (`EXP-0030`) | Low-exposure shrinkage (`0.5×`) & cold replacement proxy | Shrinkage worsened MSE `+0.1219`; cold proxy improved treated MSE `−6.6709` & K0 `−0.0274`, but `73`/`75 < 100` treated games/season | **Retain incumbent** for both arms |

### Game-optimized conditional forecasts (strictly separated from game-agnostic EI)

| Issue / EXP | Hypothesis tested | Primary result | Mechanical verdict |
| --- | --- | --- | --- |
| `#239` (`EXP-0031`, `#224`) | Historical context for conditional next-game Skills | `add_opp − recal` = **`−3.0358`** normalized NLL (all 3 CIs `< 0`; both seasons `< −3.0`; `−2.6509` vs. `agnostic`; playoffs `−5.7052`; 11/13 stats) | **`eligible_for_240`** (awaits `#170` availability/minutes) |

---

## 3. Bounded follow-ups for failed or unavailable gates

1. **G4(c) probability calibration dispersion (`slope = 1.2521` vs. `[0.85, 1.15]`):** The frozen `#39` normal/linear calibration fit on 2019–23 is slightly under-dispersed on 2023–25 (`ei_daily` `1.2521`, `team_daily` `1.1647`). A bounded rolling or re-checked calibration protocol (building on `#136`) should be registered only when Tier B (`#166`) or Tier C (`#167`) opens — do **not** retune on exposed 2023–25.
2. **G2 / G4-B / G5 external data & calendar blockers:**
   - `#219` latency monitor runs through `2026-12-13` UTC; Stage R awaits Shufinskiy `liveData` to unlock `#166` (2025–26 backfill) and `#167` (live on-court refresh).
   - `#44` shadow and `#55` live availability captures continue accumulating toward the `300`-game / `8`-week G5 minimum and `#170`/`#240` rotation-aware evaluation.
3. **Optional low-priority cleanup:** `#222` children (`#245`/`#246`) can be closed as `won't run` (given `#243` retained frozen Skills) or left blocked; `#257` (rebounding/speed-distance tracking audit) remains optional.

---

## 4. Maintainer go/no-go recommendation for R2 (`#45` DARKO / `#46` LEBRON)

- **Strict gate finding:** **NO-GO for claiming full R1++ live on-court / prospective EPM parity today**, because G2 (live on-court source), G4 (Tier B/C & Tier A calibration slope), and G5 (`≥ 300` prospective games) are not yet cleared.
- **Strategic recommendation to the maintainer:** Because **every single unblocked historical R1++ modeling hypothesis has now been tested and closed**, further historical tuning of `EI v1` on 2023–25 has clear diminishing returns (and risks overfitting exposed seasons). The remaining R1++ gates are governed by **external calendar time** (`2026-12-13` UTC `#219` monitor, Shufinskiy `liveData`, and `#44`/`#55` live season accumulation), not missing engineering. We therefore present two explicit maintainer options:
  - **Option A — Hold R2:** Wait for `#219` (`2026-12-13` UTC) → `#166`/`#167` → G5 before authorizing `#45`/`#46`.
  - **Option B — Scoped Maintainer Waiver for Historical R2 Development (Recommended):** Record an explicit maintainer waiver on G2-live / G4-B/C / G5 to begin **historical R2 DARKO (`#45`) and LEBRON (`#46`) development** on the already-verified 2004–25 canonical cohort (`#171` verified R2-ready), while keeping R1++ canonical promotion and live operational sign-off gated on `#219`/`#166`/`#167`/`#44`.

**`#45`, `#46`, and all R2 implementation remain strictly deferred until the maintainer explicitly approves Option A or Option B.**

[issue]: https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/228
