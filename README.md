# Basketball Intelligence Lab

**Reconstruct frontier NBA analytics. Benchmark them honestly. Build better basketball intelligence.**

Basketball Intelligence Lab (BIL) is an independent, research-first Python project for reproducible basketball player-impact estimation, statistical forecasting, and model comparison.

## Current focus: R1 — EPM methodology replication

Our first objective is to reproduce the published methodology behind Taylor Snarr's [Estimated Plus-Minus (EPM)](https://dunksandthrees.com/about/epm) as faithfully as possible:

1. Historical possession-level, offensive/defensive **regularized adjusted plus-minus (RAPM)**.
2. **Statistical Plus-Minus (SPM)** priors trained on independent multi-season RAPM.
3. **Estimated Skills** derived from dynamically weighted player histories.
4. **Prior-informed RAPM** combining player statistical priors with adjusted on-court evidence.
5. Time-correct evaluation, defensive tracking experiments, and documented fidelity analysis.

**We will not train a model using EPM ratings as labels.** Dunks & Threes ratings, where their use is permitted, serve only as independent external diagnostics—not a loss function, training target, or hyperparameter optimization objective.

Core R1 milestones (M0–M7) are complete with a frozen box-only Expected Impact v1 reference, local daily refresh infrastructure (M8) is running in shadow mode, and the R1++ program ([#212](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/212)) is closing remaining methodological, data-freshness, and predictive fidelity gaps before any R2 authorization.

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
- [Synthetic offensive/defensive RAPM](docs/research/rapm-synthetic.md)
- [M2 RAPM baseline report and gate assessment](docs/research/rapm-m2-report.md)
- [EPM fidelity gap audit, R1++ readiness gate and result index (#213)](docs/research/epm-fidelity-audit-and-readiness.md)
- [Permitted EPM benchmark inventory and matched contract (#225)](docs/research/epm-benchmark-inventory.md)
- [R1 box-only confirmatory report (2025–26)](docs/research/r1-report.md)
- [External EPM agreement diagnostic (2021–25)](docs/research/epm-agreement.md)
- [Refresh cadence results (#129)](docs/research/refresh-cadence.md)
- [Career RAPM (#215) and final context (#223) trials](docs/research/final-rapm-history-results.md)
- [V3-native fallback diagnosis (#253)](docs/research/v3-fallback-failure-diagnosis.md)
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

    uv sync --locked --extra dev --extra pilot --extra rapm
    uv run pytest
    uv run ruff check .
    uv run ruff format --check .
    uv run mypy src

The committed `uv.lock` pins the local development environment. CI installs the same extras with pip on Python 3.12. The [pilot guide](docs/data-pilot.md) and [synthetic RAPM guide](docs/research/rapm-synthetic.md) describe how to reproduce the research checks.

## Research standards

- Label methodological claims as **documented**, **inferred**, **experimental**, or **original**.
- Preserve source data and historical cutoff provenance; never leak future information into forecasts.
- Evaluate independently against future basketball outcomes—not only existing metrics.
- Record code commits, data versions, configurations, metrics and negative experiments.
- Prefer free data while honoring source terms, licensing and redistribution constraints.
- Keep any proprietary benchmarks separate from published datasets and trained models.

## Status

Updated **2026-11-30** (`ADR-0049`).

- **M0–M7 (Core R1) — complete:** Independent historical possession/lineup pipeline (15+ validated seasons), sparse RAPM baseline (`W2` + rolling context), box-score SPM prior, Estimated Skills, and prior-informed Expected Impact v1 (`ADR-0031`). On archived public EPM (`#40`, diagnostic only), pooled agreement is `r = 0.825` (2021–25) and `r = 0.874` on the like-for-like 2024–25 expected snapshot. On the retrospective confirmatory 2025–26 box-only holdout (`#42`, on-court frozen at 2024–25), EI trailed the daily team-rating baseline (`+0.714` margin RMSE, `+0.0404` log loss, `ei_worse`). On 2023–25 (`#129`, `ADR-0038`), daily on-court refresh closed the detectable team-level gap (`Δ = −0.000 [−0.104, +0.098]`).
- **M8 (Daily pipeline) — in progress:** Content-addressed atomic refresh (`#43`, `ADR-0039`–`0042`, 3.9 s cold daily job at 1.8 GiB RSS) passed all recovery drills. Live private local `launchd` jobs are running for the box-only shadow test (`#44`), 2026–27 availability snapshots (`#55`), 14-day metadata latency monitoring (`#255`), and weekly mirror/roster captures (`#256`).
- **R1++ (`#212`) — active:** Recent trials retained the fixed `W2` window (`#215`), rolling context offset (`#223`), and frozen raw-box prior (`#148`, `#169`). Active workstreams target exposure-shrunk defensive tracking (`#221`), centering/cold-start shrinkage (`#218`), age/era (`#222`), skill context/rotations (`#224`/`#170`), and formal R1 readiness and benchmark contracts (`#213`, `#225`).
- **Primary blocker:** Validated V2-free modern possession ingestion (`#133`, `#191`, `#219`) for 2025–26 backfill (`#166`) and 2026–27 live on-court refresh (`#167`). `#253` showed a `liveData`-free V3 route stays below the 97% floor; Stage R (`ADR-0047`, `ADR-0049`) awaits the Shufinskiy `liveData` release.
- **R2–R5 (M9–M13):** Held by maintainer direction until R1++ readiness (`#212`, `#228`) is evaluated. See [project milestones](docs/PROJECT_PLAN.md#9-project-management) and [research decisions](docs/DECISIONS.md).

This is an independent research project and is not affiliated with Dunks & Threes, DARKO, BBall Index or the NBA.
