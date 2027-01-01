# Basketball Intelligence Lab

**Reconstruct frontier NBA analytics. Benchmark them honestly. Build better basketball intelligence.**

Basketball Intelligence Lab (BIL) is an independent, research-first Python project for reproducible basketball player-impact estimation, statistical forecasting, and model comparison.

The [APEX daily build guide](docs/research/apex-upstream-daily.md) covers the 2026–27 research inputs, coach updates and replay command.

## Current focus — M12 original model research

The [updated targets](docs/research/sub13-readiness.md#updated-research-targets) are to beat **Ten + Return** on the same games and track the gap to the closing spread toward zero. Ten + Return uses the full ten-arm ensemble with minutes projected from injury reports 30 minutes before scheduled tip. Closing spreads are evaluated only after the model decision. Sub-13 RMSE remains a stretch goal.

On [3,680 exposed games](docs/research/sub13-results.md), the original ensemble scored 14.096 margin RMSE. Changing the projected minutes brought it to **13.893**. Rotation + Return reached 13.863, an uncertain further gain of 0.030. The closing spread scored 13.669. [Tracker #723](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/723) prioritizes a direct test of the minutes change.

On separate development seasons, [learning from earlier absences](docs/research/sub13-role-results.md) cut player-minute MAE from 5.207 to 4.484. Game RMSE stayed flat. Neither the [shooting adjustment](docs/research/sub13-form-results.md) nor [last season’s passing](docs/research/sub13-passing-results.md) cleared its margin test. See the [code review](docs/research/sub13-review.md) and [original protocol](docs/research/sub13-protocol.md).

**The ten-arm ensemble remains the incumbent.** On 2,455 previously inspected Gold games, margin RMSE was 13.934 for the [ensemble](docs/research/m11-final-comparative-study.md) and 14.093 for the [original direct model](docs/research/m12-direct-margin-issue-570.md). The [prospective decision](docs/research/m12-decision-issue-574.md) was inconclusive. No trial games were enrolled and no challenger was adopted.

Start with the [research tracker #635](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/635), [proposed roadmap](docs/research/post-m12-roadmap.md), [evidence and code audit](docs/research/post-m12-evidence.md) and [cross-sport research](docs/research/post-m12-transfer.md). The [M12 tracker](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/48), [research contract](docs/research/m12-contract.md) and [benchmark corrections](docs/research/m11-final-supplement-v1.md) preserve the original questions and decision rules.

<details>
<summary>Studies, negative results and open evidence needs</summary>

- **Replication research.** [VORP.app NBA xPM](docs/research/vorp-xpm.md) compares a joint possession fit and a private calibration with the October 2026 preseason release. Neither matches exactly.
- **Player impact.** [Daily skills](docs/research/m12-player-skills-546.md), [shooting luck](docs/research/m12-luck-issue-547.md) and [daily impact](docs/research/m12-impact-issue-548.md) feed the [defense swaps](docs/research/m12-defense-swaps-issue-549.md), [action-value tests](docs/research/m12-ablations-issue-550.md) and [matched possession comparison](docs/research/m12-possession-grading-issue-607.md) and [v2 grading for any pinned ratings CSV (#685)](docs/research/m12-v2-grading-issue-685.md). Keep [descriptive impact](docs/research/m12-descriptive-issue-551.md) separate. [Past-only parent fits (#636)](docs/research/m12-skills-pastonly-issue-636.md) repair the #548 prior-fit timing defect additively; v1 outputs are preserved. The [M12 v2 full-history panel (#681)](docs/research/m12-v2-panel-issue-681.md) adds 2002–2025 possessions with context columns and luck targets.
- **Availability.** [Play and start calibration](docs/research/issue-545-availability-calibration.md) and [rotations](docs/research/m12-rotations-issue-567.md) retain simple point controls. [Prospective minutes](docs/research/m12-minutes-protocol.md) still require independently witnessed rolling stints and registration.
- **Scoring.** [Pace](docs/research/m12-pace-forecast.md), [shot mix and finishing](docs/research/m12-shooting-issue-554.md) and [turnovers, fouls and rebounds](docs/research/m12-events.md) inform the [team comparison](docs/research/m12-team-issue-556.md). Keep direct margin and rolling totals as controls.
- **Player lines.** Compare the [neutral baseline](docs/research/m12-player-lines-issue-557.md) with [shot allocation](docs/research/m12-shot-allocation-issue-558.md), [rebound and assist allocation](docs/research/m12-rebound-assist-issue-559.md), the [creator rule](docs/research/m12-creator-rule-issue-609.md) and [sparse defensive events](docs/research/m12-sparse-defense-issue-560.md).
- **Context.** Use simple back-to-back effects as a [schedule control](docs/research/m12-environment.md). Chronological [comparison panels](docs/research/m12-panels-issue-637.md) rebuild the 2021–23 development folds out-of-fold against both fixed controls and plan joint power. Regularized eligible stacks, a shrunk team-residual state and depth-two error corrections do not beat the dated back-to-back control on those folds ([ensemble/team-form study](docs/research/m12-ensemble-teamform-issue-639.md)), so the simpler control is retained. [Coaches](docs/research/m12-coach-tendencies.md), [lineup interactions](docs/research/m12-complementarity-issue-565.md) and [opponent styles](docs/research/m12-style-interactions-issue-566.md) have limited support. [Observed referee effects](docs/research/referee-effects.md) lack [pregame assignment receipts](docs/research/referee-assignment-evidence.md).
- **Simulation.** The [game](docs/research/m12-simulation-issue-568.md) and [player](docs/research/m12-player-sim-issue-569.md) simulations provide accounting tests. The [candidate comparison](docs/research/m12-frozen-candidate-issue-571.md) and [remaining ablations](docs/research/m12-remainder-issue-615.md) did not qualify a replacement.
- **Live evidence.** [Reference qualification](docs/research/m12-prospective-qualification.md), [live-production qualification](docs/research/m12-live-qualification-issue-638.md), [delivery rehearsal](docs/research/m12-delivery-rehearsal.md), [witness corrections](docs/research/m12-witness-v2-issue-618.md), [preregistration](docs/research/m12-preregistration-issue-572.md) and [skipped cohort](docs/research/m12-cohort-issue-573.md) document remaining readiness gates. The lean live darko producer (#676) is documented in [m12-v2-live-darko-issue-676](docs/research/m12-v2-live-darko-issue-676.md).
- **Prospective preregistration v2 (#680, ADR-0080).** The [15-week lean-control protocol](docs/research/m12-preregistration-v2-issue-680.md) remains a dry run. On the December 14 schedule pin the [#704 burn-in](docs/research/m12-live-burnin-issue-704.md) can reach at most 86/114 verified games against 109 required. [Offline recovery #724](docs/research/m12-offline-sealer-recovery-issue-724.md) documents the dependency failure and tested recovery path. Enrollment remains blocked.
- **Coverage.** The [matchup engine](docs/research/m12-defense-engine-486-completion.md) passed court tests but missed [player-level gates](docs/research/m12-486-holdout-results.md). [Early historical data](docs/research/issue-492-tractable-scope.md) and the [masked feature bridge](docs/research/issue-629-router-head-bridge.md) have separate limitations.

</details>

## R1 — EPM methodology replication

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
- [Live jobs: watchdog, archive and environments](docs/operations.md)
- [BILL, the local website](docs/site.md)
- [Validation strategy](docs/validation-strategy.md)
- [Evaluation run manifest](docs/run-manifest.md)
- [Research decisions](docs/DECISIONS.md)
- [Experiment log](docs/experiment-log.md)

## AI-assisted development

Repository-wide instructions for coding agents are in [AGENTS.md](AGENTS.md). Agents should follow the current [project plan](docs/PROJECT_PLAN.md), relevant GitHub Issues and PR review gates.

Agent session handoffs live in [docs/agent-runs/](docs/agent-runs/README.md); use its [handoff template](docs/agent-runs/TEMPLATE.md) to preserve tested progress and next steps. Architecture decisions continue in the existing [docs/DECISIONS.md](docs/DECISIONS.md), rather than a second decisions directory.

## Development setup

Use an isolated environment for development. Scheduled jobs need their own dependencies and can break when a checkout environment is resynced.

Requirements: Python 3.11+ (CI uses 3.12). Recommended: [uv](https://docs.astral.sh/uv/).

    uv sync --locked --extra dev --extra pilot --extra rapm --extra openrapm --extra pulse --extra availability
    uv run pytest
    uv run ruff check .
    uv run ruff format --check .
    uv run mypy src

The `pulse` extra (LightGBM, XGBoost, CatBoost) needs the OpenMP runtime on macOS: `brew install libomp`. The committed `uv.lock` pins the local development environment. CI uses locked uv on Python 3.12 with the same extras except availability. The [pilot guide](docs/data-pilot.md) and [synthetic RAPM guide](docs/research/rapm-synthetic.md) describe how to reproduce the research checks.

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
- **#678 live #170 sealer.** The [T−30 availability sealer](docs/research/m12-v2-live-sealer-issue-678.md) uses RFC 3161 receipts. The [December 19 audit](docs/research/m12-offline-sealer-recovery-issue-724.md) found the installed interpreter missing NumPy. Only offline recovery has been verified.
- **#679 lean qualification (2026-12-15)** — Lean-set (EI/darko/EPM v2) live qualification with matched-minutes variant, exact independent replay, and a timed daily rehearsal (~16 s, 3.78 GiB peak): [m12-v2-lean-qualification-issue-679.md](docs/research/m12-v2-lean-qualification-issue-679.md).
- **#691 scipy Cholesky replay (2026-12-15)** — Frozen LEBRON descriptive build replayed locally bit-for-bit under both native scipy `cho_*` and a numpy patch (no mismatch, no rebind); repo-wide guard test added: [scipy-cholesky-exposure-issue-691.md](docs/research/scipy-cholesky-exposure-issue-691.md).

This is an independent research project and is not affiliated with Dunks & Threes, DARKO, BBall Index or the NBA.
