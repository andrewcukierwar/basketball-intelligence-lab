# Basketball Intelligence Lab

**Reconstruct frontier NBA analytics. Benchmark them honestly. Build better basketball intelligence.**

Basketball Intelligence Lab (BIL) is an independent, research-first Python project for reproducible basketball player-impact estimation, statistical forecasting, and model comparison.

## Current focus — M12 original model research

The [M12 tracker](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/48) and [BIL v1 research contract](docs/research/m12-contract.md) define the first minutes experiment and separate promotion criteria for future game forecasts. See the [ten-arm benchmark](docs/research/m11-final-comparative-study.md) and its [corrections](docs/research/m11-final-supplement-v1.md) for development evidence.

The [minutes rehearsal](docs/research/m12-delivery-rehearsal.md) exercises forecast delivery on synthetic games. Prospective enrollment still requires independent timestamps and rolling substitution history. The team studies compare [pace](docs/research/m12-pace-forecast.md), [shot mix and finishing](docs/research/m12-shooting-issue-554.md), and [turnovers, free throws and rebounds](docs/research/m12-events.md) on historical games. The [coach tendencies study](docs/research/m12-coach-tendencies.md) tests leave-team-season-out coach priors for pace, three-point share and bench depth and finds no gain. The [referee partial-pooling diagnostic](docs/research/referee-effects.md) finds only a tiny retrospective postgame foul-rate association (placebo and negative controls null, silver fold null) and retains the crew-blind baseline for any pregame use: witnessed assignment receipts are zero per the [#563 audit](docs/research/referee-assignment-evidence.md). The [opponent-style interactions study](docs/research/m12-style-interactions-issue-566.md) predeclares one interaction per channel (rim pressure vs protection, ball security vs pressure, offensive vs defensive rebounding) against the same main-effects forecasts and reports Holm-adjusted Gold verdicts.

The [team comparison](docs/research/m12-team-issue-556.md) retains direct margin and rolling total controls. The [player-line study](docs/research/m12-player-lines-issue-557.md) reproduces the neutral baseline and separates historical roster proxies from verified nonappearances. The [sparse-defense study](docs/research/m12-sparse-defense-issue-560.md) tests steals, blocks and personal fouls under Poisson and negative-binomial distributions, retaining the neutral baseline. The [schedule study](docs/research/m12-environment.md) tests rest, travel, city elevation and standings against fixed player projections. The [prospective qualification](docs/research/m12-prospective-qualification.md) rehearses the ten-arm reference on prior game-days and finds only `ei_daily` conditionally ready for 2026-27 (plus `team_daily`/`hca` baselines prospectively ready).

The [daily skills study](docs/research/m12-player-skills-546.md) compares 17 player skills and flags uncertainty for players with limited history. Use its pregame export for forecasting. The [shooting-luck study](docs/research/m12-luck-issue-547.md) retains raw points for the next impact experiment. The [daily impact study](docs/research/m12-impact-issue-548.md) combines those skill priors with prior-centered lineup residuals and compares the combined rating against each simpler baseline on identical later possessions. The [shot-allocation study](docs/research/m12-shot-allocation-issue-558.md) allocates team attempt budgets to players at fixed #557 minutes and pace and tests vacancy redistribution and skills conversion against the neutral baseline. The [availability calibration study (#545)](docs/research/issue-545-availability-calibration.md) scores play/start probabilities and conditional minutes on historical and 2026 snapshot slices — simple probabilities are retained where calibration or effective sample size fails, with no contamination of the prospective #544 trial. The [joint rotation sampler (#567)](docs/research/m12-rotations-issue-567.md) turns those inputs into exactly feasible five-player rotations (240 regulation minutes, +25 per overtime) with absence scenarios and seeded uncertainty, while preserving the deterministic proportional minutes control as the point forecast. The [lineup complementarity study (#565)](docs/research/m12-complementarity-issue-565.md) reproduces the 98.03% single-game lineup-pair sparsity audit and tests three frozen trait interactions beyond the additive reference — supported descriptively on Gold pooled folds only, with one term reversing in exposed Silver, so treat all results as observed-lineup diagnostics, not pregame projections. The [direct-margin study (#570)](docs/research/m12-direct-margin-issue-570.md) fits weekly-frozen game-margin weights on those ratings against the ten-arm reference and a minutes-matched prior control: the on-court residual clearly beats the control, but game tuning does not beat the ten-arm, which is retained (retrospective replay only). The [defensive component-swap study (#549)](docs/research/m12-defense-swaps-issue-549.md) holds DARKO/EPM v2 offense fixed and substitutes xPM, ARC, and BIL defense with train-window recentering: xPM and ARC defense improve both references on exposed folds, the BIL defense does not, and the #486/#487 corrections to it are not supported. The [descriptive impact study](docs/research/m12-descriptive-issue-551.md) estimates actual-points offensive/defensive impact and cumulative value over a selected period (season-to-date and retrospective completed-period modes, exact team reconciliation, named league-average and replacement baselines), kept separate from pregame features. The [mechanism ablation study](docs/research/m12-ablations-issue-550.md) then tests OpenRAPM team-credit conservation, ARC action value and PULSE stint updating one change at a time against that rating: action value is retained as a development candidate, while credit redistribution and stint updating are dropped under the predeclared Holm/runtime rule. The [rebound/assist allocation study](docs/research/m12-rebound-assist-issue-559.md) allocates projected team rebound, assist and turnover opportunities at the same minutes and pace with explicit team categories, retaining direct recent rates after the level step fails for rebounds/assists and the role variant collapses. The [joint game simulator (#568)](docs/research/m12-simulation-issue-568.md) draws one shared pace per game and plays possession-by-possession events (turnovers, shots, foul trips, offensive-rebound continuations, repeated overtime) from the #556 team rates and #567 rotations, with player effects centred on the expected rotation, and is compared against the deterministic and independent-Poisson controls on Gold 2024-25. The [player-simulation reconciliation study (#569)](docs/research/m12-player-sim-issue-569.md) attributes paired #568-style events to on-court players with slice-local recomputed shares and per-draw conservation asserts, publishes conditional/unconditional player distributions and an absence-scenario covariance diagnostic, and retains the deterministic means for all core stats under the contract gates on the bounded 40-game slice (steals/blocks/PF withheld). The [frozen-candidate study (#571)](docs/research/m12-frozen-candidate-issue-571.md) compares the direct-margin models and the simulator against the ten-arm reference on a 300-game common set under predeclared contract gates (≥1% relative RMSE, week-interval and ≥20-week rules): neither challenger passes, so the selection is `null_insufficient_evidence`, the ten-arm reference is retained, and independent reproduction remains pending (retrospective replay only).## R1 — EPM methodology replication The [preregistration study (#572)](docs/research/m12-preregistration-issue-572.md) freezes the prospective margin-RMSE protocol, sample-size derivation and forecast-freeze manifest before any enrollment: readiness is no-go (no qualifying challenger from #571, the ten-arm is not prospectively ready per #541, and the required sample exceeds the remaining 2026-27 schedule), so no dates are enrolled. The [cohort study (#573)](docs/research/m12-cohort-issue-573.md) implements the enrollment guard, sealed-receipt verification and independent scorer for that protocol and records the resulting skipped trial: the no-go bars collection, so zero forecasts were collected and the deterministic skipped-trial record is passed to the final review. The [decision study (#574)](docs/research/m12-decision-issue-574.md) publishes the independent go/no-go from those bound artifacts: the primary prospective margin claim is inconclusive/no-go, secondary outputs are development-only, and descriptive ratings are supported as descriptive only — no adoption and no deployment authorized. The [possession-grading study (#607)](docs/research/m12-possession-grading-issue-607.md) grades the #548 rating against the ten-arm possession ensemble at shared possession keys (context-matched primary contrast): the ten-arm wins level-free by ≈8 MSE in both Gold folds, corroborating retention (retrospective replay only). The [count-based creator-rule study (#609)](docs/research/m12-creator-rule-issue-609.md) tests a projected-volume primary-creator definition with creator-only redistribution, which fixes the #559 fringe selection mechanically but fails the predeclared creator-absent gate, so no creator redistribution is adopted. The [pre-1996 tractable-scope study (#492)](docs/research/issue-492-tractable-scope.md) repairs the source-audit defects, lands the offline Era-1 LeagueGameLog canonicalizer and 1993–96 team/game hardening artifacts, and amends the tiered contract with a no-mean-imputation mask-aware router specification — while 1946–93 game data remains blocked on the maintainer capture pilot (#502). The [frozen-candidate study (#571)](docs/research/m12-frozen-candidate-issue-571.md) compares the direct-margin models and the simulator against the ten-arm reference on a 300-game common set under predeclared contract gates (≥1% relative RMSE, week-interval and ≥20-week rules): neither challenger passes, so the selection is `null_insufficient_evidence`, the ten-arm reference is retained, and independent reproduction remains pending (retrospective replay only). The [#571 remainder study (#615)](docs/research/m12-remainder-issue-615.md) delivers the predeclared one-at-a-time ablations, per-output locks, uncertainty-vs-fixed comparison, live-deadline rehearsal and interval sharpness/coverage study on the same frozen definitions: no additional output locks at current coverage, and the ten-arm reference and deterministic controls are retained (retrospective replay only).## R1 — EPM methodology replication The [preregistration study (#572)](docs/research/m12-preregistration-issue-572.md) freezes the prospective margin-RMSE protocol, sample-size derivation and forecast-freeze manifest before any enrollment: readiness is no-go (no qualifying challenger from #571, the ten-arm is not prospectively ready per #541, and the required sample exceeds the remaining 2026-27 schedule), so no dates are enrolled. The [witness-correction study (#618)](docs/research/m12-witness-v2-issue-618.md) defines a hash-chained v2 bundle so witnessed corrections can verify under the frozen one-payload-per-slot witness (synthetic machinery only; no enrollment authorized). The [#486 completion study](docs/research/m12-defense-engine-486-completion.md) moves the as-of matchup API into src (byte-identical validator replay), finds no aggregation leakage in the shooting-conversion gain (player-destroying placebos reverse it; the signal is mostly 2P), and freezes the 2023–25 holdout preregistration pending the upstream anchor extension. The [Era-1 router/head + box-withholding bridge study (#629)](docs/research/issue-629-router-head-bridge.md) implements the ADR-0077 no-mean-imputation mask router with masked per-36/per-game/total-REB heads and executes the frozen box-withholding bridge on modern pinned data as a labelled simulation (no Era-1-native labels exist until the #502 pilot lands). The [#630 anchor extension and holdout replay](docs/research/m12-486-holdout-results.md) then extended the #249 box anchor to 2023–25 as a new versioned anchor (2019–2022 folds byte-identical) and ran the preregistered replay once: all three candidate arms pass both court gates but fail the chronological K0 overall gate, so none is supported or promoted.
Our first objective is to reproduce the published methodology behind Taylor Snarr's [Estimated Plus-Minus (EPM)](https://dunksandthrees.com/about/epm) as faithfully as possible:

1. Historical possession-level, offensive/defensive **regularized adjusted plus-minus (RAPM)**.
2. **Statistical Plus-Minus (SPM)** priors trained on independent multi-season RAPM.
3. **Estimated Skills** derived from dynamically weighted player histories.
4. **Prior-informed RAPM** combining player statistical priors with adjusted on-court evidence.
5. Time-correct evaluation, defensive tracking experiments, and documented fidelity analysis.

**We will not train a model using EPM ratings as labels.** Dunks & Threes ratings, where their use is permitted, serve only as independent external diagnostics—not a loss function, training target, or hyperparameter optimization objective.

## Long-term research

| Program | Focus |
| --- | --- |
| **R1 EPM** | Methodology-first independent replication |
| **R2 Frontier models** | DARKO/DPM, LEBRON, BPM, and other relevant approaches |
| **R3 Comparison** | Common datasets, temporal benchmarks and ablations |
| **R4 Original model** | Dynamic player talent, context, interactions, uncertainty |
| **R5 Platform** | Daily player/team intelligence, forecasts, simulations, explainable analytics |

## Documentation

- [Full project plan](docs/PROJECT_PLAN.md)
- [Initial issue backlog](docs/INITIAL_BACKLOG.md)
- [Architecture](docs/architecture.md)
- [EPM methodology evidence](docs/research/epm-methodology.md)
- [Methodology uncertainty register](docs/research/epm-uncertainties.md)
- [Data-source audit](docs/data-sources.md)
- [Canonical data contracts](docs/data-contracts.md)
- [2022–23 possession pilot](docs/data-pilot.md)
- [Stint-split FT-aware v1.1 exposure build (#628)](docs/research/stint-split-ftaware-results.md)
- [Synthetic offensive/defensive RAPM](docs/research/rapm-synthetic.md)
- [M2 RAPM baseline report and gate assessment](docs/research/rapm-m2-report.md)
- [EPM fidelity gap audit, R1++ readiness gate and result index (#213)](docs/research/epm-fidelity-audit-and-readiness.md)
- [Permitted EPM benchmark inventory and matched contract (#225)](docs/research/epm-benchmark-inventory.md)
- [M11 comparative benchmark protocol and replay commands](docs/research/m11-benchmark-protocol.md)
- [R1 box-only confirmatory report (2025–26)](docs/research/r1-report.md)
- [External EPM agreement diagnostic (2021–25)](docs/research/epm-agreement.md)
- [Refresh cadence results (#129)](docs/research/refresh-cadence.md)
- [Career RAPM (#215) and final context (#223) trials](docs/research/final-rapm-history-results.md)
- [V3-native fallback diagnosis (#253)](docs/research/v3-fallback-failure-diagnosis.md)
- [DARKO / DPM methodology specification (#296)](docs/research/darko-methodology.md)
- [M9 DARKO / DPM validation v1 (#299/#300)](docs/research/darko-dpm-validation.md)
- [M9.6 DARKO / DPM validation v2: corrected folds & daily calibration (#305)](docs/research/darko-dpm-validation-v2.md)
- [Daily refresh guide and recovery runbook](docs/refresh.md)
- [Validation strategy](docs/validation-strategy.md)
- [Evaluation run manifest](docs/run-manifest.md)
- [Research decisions](docs/DECISIONS.md)
- [Experiment log](docs/experiment-log.md)

## AI-assisted development

Repository-wide instructions for coding agents are in [AGENTS.md](AGENTS.md). Agents should follow the current [project plan](docs/PROJECT_PLAN.md), relevant GitHub Issues and PR review gates.

Agent session handoffs live in [docs/agent-runs/](docs/agent-runs/README.md); use its [handoff template](docs/agent-runs/TEMPLATE.md) to preserve tested progress and next steps. Architecture decisions continue in the existing [docs/DECISIONS.md](docs/DECISIONS.md), rather than a second decisions directory.

## Development setup

The repository begins as a lightweight Python research scaffold; modeling and ingestion dependencies will be added based on verified requirements.

Requirements: Python 3.11+ (CI uses 3.12). Recommended: [uv](https://docs.astral.sh/uv/).

    uv sync --locked --extra dev --extra pilot --extra rapm --extra pulse
    uv run pytest
    uv run ruff check .
    uv run ruff format --check .
    uv run mypy src

The `pulse` extra (LightGBM, XGBoost, CatBoost) needs the OpenMP runtime on macOS: `brew install libomp`. The committed `uv.lock` pins the local development environment. CI installs the same extras with pip on Python 3.12. The [pilot guide](docs/data-pilot.md) and [synthetic RAPM guide](docs/research/rapm-synthetic.md) describe how to reproduce the research checks.

## Research standards

- Label methodological claims as **documented**, **inferred**, **experimental**, or **original**.
- Preserve source data and historical cutoff provenance; never leak future information into forecasts.
- Evaluate independently against future basketball outcomes—not only existing metrics.
- Record code commits, data versions, configurations, metrics and negative experiments.
- Prefer free data while honoring source terms, licensing and redistribution constraints.
- Keep any proprietary benchmarks separate from published datasets and trained models.

## Status

R1 through M9 snapshot **2026-12-03** (`ADR-0051`, M9.6 `#305`).

- **M0–M7 (Core R1) — complete:** Independent historical possession/lineup pipeline (16 `gold` seasons), sparse RAPM baseline (`W2` + rolling context), box-score SPM prior, Estimated Skills, and prior-informed Expected Impact v1 (`ADR-0031`). On archived public EPM (`#40`, diagnostic only), pooled agreement is `r = 0.825` (2021–25) and `r = 0.874` on the like-for-like 2024–25 expected snapshot. On the retrospective confirmatory 2025–26 box-only holdout (`#42`, on-court frozen at 2024–25), EI trailed the daily team-rating baseline (`+0.714` margin RMSE, `+0.0404` log loss, `ei_worse`). On 2023–25 (`#129`, `ADR-0038`), daily on-court refresh closed the detectable team-level gap (`Δ = −0.000 [−0.104, +0.098]`).
- **ADR-0051 Data Foundation Reset & M8 (Daily live pipeline) — active:** User-operated Mac mini `launchd` collectors are running for nightly GitHub-backed 2026–27 Parquets (`postgame-github`), daily pregame player movements and ESPN injuries/scoreboard (`pregame`), box-only shadow (`#44`), `#55` injury PDFs, latency monitoring (`#255`), and weekly mirror captures (`#256`). Full `silver` admission (`≥ 95%` floor, all 26 per-game accounting checks) unblocked 2025–26 daily EI replay (`#166`); 2026–27 `silver_preliminary` unblocked live possessions (`#167`, `303/303` captured feed games), ESPN box-score crosswalks (`#303`), and daily 2026–27 EI refresh (`#304`, `303/306 = 99.02%` completed regular-season schedule, `10` verified / `4` partial of `26` checks pending primary `liveData`/`V3` feeds).
- **R1++ (`#212`) — active:** Candidate freeze and readiness audit (`#226`–`#228`) are complete, `#282` delivered the pragmatic roster/movement/alias path, and `#239` qualified opponent context for Estimated Skills. Remaining P1 work targets availability-aware pregame minutes (`#170`), expected rotations (`#240`/`#224`), and checked-lineage EPM calibration (`#283`).
- **M9 (R2 DARKO / DPM) — M9.1–M9.6 complete:** Under the `ADR-0051` scoped waiver (`#228` Option B), our zero-DARKO-label DARKO/DPM replication (per-stat Kalman skill engine + pure-NumPy Ridge/GBDT Box DPM + exponentially decayed on-court DPM) is validated through M9.6 (`#305`, `H730` + `(6000, 12000)`). It beats frozen `ei_daily` on out-of-sample possession MSE on both 2023–25 Gold (`-1.5784 [-2.9250, -0.2643]`, previously inspected) and 2025–26 Silver (`-2.1423 [-4.0690, -0.1731]`, development-exposed), and walk-forward daily pre-2023 margin calibration significantly beats block calibration on both cohorts.
- **M10–M13 update (2026-12-12)** — All nine families are represented in the M11 comparison. M12 research is underway. M13 public delivery remains separate. See [project milestones](docs/PROJECT_PLAN.md#9-project-management) and [research decisions](docs/DECISIONS.md).

This is an independent research project and is not affiliated with Dunks & Threes, DARKO, BBall Index or the NBA.
