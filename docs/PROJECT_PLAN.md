# Basketball Intelligence Lab — Project Plan

**Version:** 0.4 (2026-12-13)

**Status:** The nine replication families have a [shared M11 benchmark](research/m11-final-comparative-study.md) and [corrected interpretation](research/m11-final-supplement-v1.md). [M12](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/48) retains the full ten-arm reference after a [no-go on prospective enrollment](research/m12-decision-issue-574.md). M8 prospective evidence and source coverage remain separate gates.

**Initial research program:** R1 — Estimated Plus-Minus (EPM) methodology replication  
**Repository:** andrewcukierwar/basketball-intelligence-lab

## 1. Mission

Basketball Intelligence Lab (BIL) is an independent research and machine-learning project to reconstruct, audit, compare, and improve frontier basketball analytics methodologies.

**Working principle: Reproduce first. Understand second. Improve third.**

Our first goal is to reproduce the *methodology* of Taylor Snarr's Estimated Plus-Minus (EPM) as faithfully as publicly documented and feasible with primarily free NBA data. We aim to recreate the key mechanisms: possession-level RAPM, statistical plus-minus trained on long-term RAPM, dynamic Estimated Skills, and prior-informed RAPM. The objective is an independent, reproducible EPM-like model—not a supervised emulator of Dunks & Threes ratings.

Longer term, replicate DARKO/DPM, LEBRON, and other important approaches; establish uniform historical and prospective comparisons; design an original Basketball Intelligence model; and provide player, lineup, team, and game intelligence through a well-documented platform.

## 2. Non-negotiable research rules

1. **No EPM-label training.** Never fit a model to EPM outputs, use them live, or put them in an ensemble. Do not create a disguised EPM imitation model. Within [ADR-0148](DECISIONS.md), private EPM exports may serve offline as diagnostics and to narrow undocumented *structural* choices of the EPM-replication arm. All final fits, ensembles and gates rest on independent basketball outcomes.
2. **Methodology provenance.** Label every decision **Documented**, **Inferred**, **Experimental**, or **Original**. Preserve exact sources, revision dates, and open questions.
3. **Keep reference replications separate from innovations.** An experiment that changes the methodology for higher accuracy must not silently change the EPM-reference baseline.
4. **Avoid temporal leakage.** Point-in-time forecasts use only information that would have been available at the timestamp, including model training state, features, availability information, and minutes projections.
5. **Measure validity independently.** Agreement with a proprietary metric is *not* evidence of predictive accuracy. Evaluate future player statistics, on-court outcomes, team margins, probability calibration, and stability separately.
6. **Reproducibility.** Record code revision, source snapshots, run configuration, time cutoffs, seeds, coefficients, exclusions, and results. Preserve negative experiments.
7. **Free-first data sourcing.** Prefer free, transparent sources; document usage rights and quality limitations. No redistribution of restricted data. Keep any later paid benchmark data segregated.
8. **No fabricated precision.** Never claim exact EPM fidelity when formulas, private features, or model parameters are unpublished.

## 3. Programs and milestones

| Program | Purpose | Planned milestones |
| --- | --- | --- |
| **R1 — EPM methodology replication** | Build, validate, and operate independent EPM-like impact ratings | M0–M8 |
| **R2 — Frontier replications** | DARKO/DPM, LEBRON, PIPM, BPM 2.0, OpenRAPM, xPM, PULSE, ARC/LOKI | M9–M10d, M11a–M11c |
| **R3 — Comparative research** | Common datasets, point-in-time evaluation, cross-model ablations (v1 before frontier models; final across all 9 models) | M11 (v1 & final) |
| **R4 — Original intelligence model** | Novel player and team talent, context, interactions and uncertainty | M12 |
| **R5 — Public intelligence platform** | Daily ratings, forecasts, research dashboards, explainability | M13 |

**Scope guardrail:** Until R1 has a sound RAPM baseline and data quality foundation, do not build a frontend, attempt sports-market optimization, or pursue sophisticated neural models.

## 4. R1 target: modern EPM methodology

Target the documented **2026–27 EPM architecture**, while noting that some published training periods reflect the historical components and some implementation details are proprietary.

### 4.1 RAPM foundation

Build offense/defense adjusted plus-minus from lineup/possession observations. Include proper player signs, contextual controls, regularization, home court, score effects, and multi-season history. Use sparse linear algebra; explore exact equivalence between possession and suitably aggregated stint representations.

A conceptual model is:

\[
\min_\beta (y-X\beta)^T W (y-X\beta)+\lambda\|\beta\|^2
\]

Explicitly define response scales, baseline/identification, defensive sign, normalization, possession grouping, weighting, and garbage-time handling before making player comparisons.

### 4.2 Statistical Plus-Minus (SPM)

Estimate offensive and defensive impact priors from player statistics with **long-term independent RAPM as the training target**.

EPM documents box-score SPM training on 2003–04 through 2022–23 data and a defensive-tracking SPM trained using 2017–18 through 2022–23 data. Reconstruct suitable training panels, reliability weights, available feature families, and chronological validation. Begin with an interpretable linear model; test nonlinear alternatives as *explicitly experimental*, not as undocumented facts about EPM.

### 4.3 Estimated Skills

Forecast the player's underlying statistical skills rather than directly using noisy season-to-date box-score values. Implement statistic-specific historical shrinkage, exponential recency weighting, and Differential Evolution for optimizing decay parameters against subsequent statistical outcomes. Extend with aging, team/opponent strength, home/rest, seasonality, league trends and other documented context. Keep game-agnostic versus game-specific predictions distinct.

Evaluate every skill forecast against appropriate next-game losses and simple historical baselines.

### 4.4 Prior-informed RAPM

Generate the offensive/defensive SPM priors from Estimated Skills, then regularize career-weighted RAPM toward them.

A useful *conceptual* objective—not asserted to be the exact private EPM formulation—is:

\[
\hat\beta=\arg\min_\beta\left[(y-X\beta)^T W(y-X\beta)+(\beta-\mu)^T\Lambda(\beta-\mu)\right]
\]

Here \(\mu\) is the SPM prior and \(\Lambda\) controls regularization toward it. Support dated histories, age-of-observation weighting, and explicit calibration/centering conventions. Examine differences between statistical prior and on-court residual contributions.

### 4.5 Output families

- **Expected impact:** Daily, forward-looking offensive, defensive, and total points per 100 possessions, with data cutoff, model version, prior, and residual diagnostics.
- **Actual impact:** Season-specific retrospective evaluation with preseason prior and within-season evidence, treated as a separate later milestone.
- **Scope:** Expand toward all supported regular-season and playoff observations since 2001–02, preserving gaps and exclusions rather than masking them.

## 5. R1 execution phases

Each phase has a practical deliverable and **exit gate**. Exact calendar deadlines will be assigned after profiling the data.

### M0 — Research and repository foundation

- Establish Python package, testing, formatting, typing, CI and architecture documentation.
- Maintain source registry, data rights ledger, methodology evidence matrix, and unknowns register.
- Define source-independent schemas for game, player, team, play, possession, stint and as-of timestamps.
- Establish configuration/run identification, reproducibility conventions, and decision records.
- Review primary EPM documentation, capture uncertain features/weights/formulas, and identify testable hypotheses.

**Exit gate:** Repo tooling passes; a reviewable EPM technical specification and source/data audit exist. No model assumptions are presented as sourced facts.

### M1 — Historical NBA dataset

- Choose canonical raw historical feed(s); preserve immutable source snapshots and hashes.
- Start with one season (candidate 2022–23) before historical expansion.
- Reconstruct possessions and five-player on-court lineups; reconcile substitution edge cases and technical free throws.
- Resolve stable player IDs across sources, team changes and playoff games.
- Validate score reconciliation, minutes/plus-minus totals, on-court identities, duplicate events, and chronology against independent source(s).
- Build reproducible Parquet/DuckDB/Polars data pipeline and coverage report.

**Exit gate:** A training-ready one-season dataset passes documented invariants, reconciliation tolerances, coverage thresholds and exception reporting.

### M2 — Independent offensive/defensive RAPM

- Implement sparse design matrices and ridge estimators; benchmark against independent reference implementations.
- Add synthetic known-coefficient simulations, sensitivity checks, and solver-equivalence tests.
- Introduce home, score-state, temporal and regularization choices separately.
- Fit multi-season RAPM and test coefficient stability by sample/window.

**Exit gate:** Numerical correctness demonstrated on controlled cases; multi-season impact ratings and holdout reports reproducible.

### M3 — RAPM-trained Statistical Plus-Minus

- Construct long-term RAPM training targets with explicit exposure/reliability treatment.
- Define offensive, defensive and context feature families.
- Train separate offensive and defensive box-score priors.
- Use time-aware/out-of-fold prior construction to prevent leakage; report age/role/minutes slices.
- Compare interpretable baseline with experimental nonlinear choices.

**Exit gate:** A documented, independent SPM prior with holdout evaluation and ablations.

### M4 — Estimated Skills engine

- Generate player-game timelines, rate denominators, shrinkage and stat-specific recency.
- Fit decay/stabilization parameters using Differential Evolution and strictly future targets.
- Add aging and context, one controlled factor at a time.
- Build as-of-date predictions and next-game statistical backtests.

**Exit gate:** Reproducible skill forecasts evaluated against career, season, and simple recency baselines.

### M5 — EPM-style integration v1

- Combine predicted skills → SPM prior → prior-informed, decayed RAPM.
- Produce offense, defense, total impact and intermediate decomposition.
- Implement dated snapshots, sparse solvers, hyperparameter selection via chronological folds.
- Validate outputs and improve runtime within measured resource constraints.

**Exit gate:** Full end-to-end independent EPM-style results; all model choices documented; zero EPM-label training.

### M6 — Defensive tracking and difficult cases

- Audit historical public tracking coverage; integrate available defense/shot-contest/matchup/hustle features.
- Test tracking-informed SPM against box-only prior; analyze low-minute players, rookies, defensive specialists, missingness and season shifts.
- Record remaining gaps from EPM's private feature set.

**Exit gate:** Clear incremental impact and limitations documented—not assumed.

### M7 — Reproduction and external comparison

- Publish methodological evidence matrix, replication assumptions, full ablations, uncertainty, performance and data coverage.
- On appropriately permitted benchmark samples, compare EPM offense/defense/total ratings using Pearson/Spearman, MAE/RMSE, signed bias, top-N overlap and stratified residuals.
- Keep fidelity diagnostics separate from independent future-outcome validation and never fit to Dunks & Threes outputs.
- Clearly distinguish retroactively reconstructed ratings from genuine as-of-date model predictions.

**Exit gate:** Auditable EPM replication report and reproducible public research artifacts where permissions allow.

### M8 — Reliable daily pipeline

- Incremental ingestion, quality gates, stat/impact refresh, versioned historical snapshots, alerts, backups and recoverable scheduling.
- Measure runtime, memory, data freshness and model drift; avoid heavy rebuilds when unnecessary.
- Defer frontend until data and rating reliability are demonstrated.

**Exit gate:** Daily forecasts/ratings with correct cutoff times, rollback/recovery and monitoring.

## 6. Evaluation contracts

Establish a single framework usable by all future models.

**Fidelity to EPM (external only):** Pearson, Spearman, offense/defense/total MAE/RMSE, mean signed error, top-20 overlap, rank stability and segment-specific residuals; only if benchmark use is permitted.

**Independent validity:** Next-game stat predictive likelihood/error; held-out lineup/possession and future player-on-court performance; team margins with clearly documented minutes assumptions; eventual win probabilities and calibrated uncertainty.

**Historical experiment types:**
- *Retrospective reconstruction:* Model may have been trained with later historical data; cannot be called live-equivalent.
- *Rolling-origin backtest:* Refits and features respect each historical cutoff.
- *Prospective paper forecast:* Forecast snapshot frozen before result and reviewed after outcome.

Never leak realized minutes into a supposed pregame forecast. An *oracle-minutes* evaluation may be used only as an explicitly labeled diagnostic to isolate player-impact quality.

Track train/validation/untouched test boundaries, multiple testing, stability over time, and no-future-information checks. Benchmark against simple models before advanced techniques.

## 7. Technical design and compute

Default: Python (uv), Parquet, DuckDB, Polars, SciPy sparse linear algebra, scikit-learn/statsmodels, pytest, Ruff, mypy, GitHub Actions. Use XGBoost/LightGBM, Optuna, MLflow, API/frontend and scheduling only when a validated requirement appears.

Target local-first computation, including a 16-GB Apple Silicon Mac mini. Benchmark representative matrices, use chunking and sparse solvers, and avoid promising full-daily 25-season fits until measured.

Core module boundaries: data ingestion → canonical datasets → as-of skill features → independent SPM/RAPM implementations → EPM integration → evaluation → reporting → scheduled production.

Each run should contain: code commit, config hash, source data/version hashes, feature cutoffs, training/validation periods, seeds, model parameters, outputs, metrics and provenance.

## 8. Future programs

### R2 — Methodology replication

R2 targets **eight** additional public-data impact models alongside R1 EPM (**nine total models**), ordered to maximize component reuse and to establish a shared frozen benchmark (`M11 v1`) before the three less-specified frontier architectural replications.

#### Phase 1 — Core & exact/near-exact baselines (before `M11 v1`)

- **DARKO / Daily Plus-Minus (`M9`, complete):** Reconstruct dynamically updated underlying skills, per-stat Kalman filtering, aging curves, rookie priors, Ridge/GBDT Box DPM, and exponentially decayed on-court DPM.
- **LEBRON (`M10`, in progress — `#46`):** Reconstruct published luck-adjusted plus-minus (`#314`), PBP/shot-detail offensive role proxies (`#315`), role-padded `boxBRON` priors (`#316`), and prior-informed luck-adjusted RAPM (`#317`–`#318`).
- **PIPM (`M10b` — `#328`):** Reconstruct Jacob Goldstein's Player Impact Plus-Minus using player-level luck-adjusted on/off (`O/D-On/Off`), luck-adjusted on-court rating vs. league average (`O/D-AVG`), the documented `boxPIPM` prior, Goldstein's second-stage combination weights, BPM-style team adjustment, and Wins Added—reusing M10's luck-attempt extraction and `boxPIPM` foundations.
- **BPM 2.0 (`M10c` — `#335`):** Implement Daniel Myers's published Box Plus/Minus 2.0 formula (Position 1–5 linear interpolation matrix, offensive role estimation, team-average constraint, low-minute regression, and VORP) as the pure box-score reference floor.
- **OpenRAPM (`M10d` — `#340`):** Replicate Nathan Walker's open-source prior-informed RAPM pipeline (`bbstats/openrapm`, pinned at MIT commit `06f3845`—RAPM labels, player-grouped LightGBM `box_prior`, `Box Adj` teammate reallocation, prior-informed season RAPM, and held-back-game within-/between-team `prior_shrink`), building on BIL's existing solver-equivalence benchmark ([rapm-open-benchmark.md](research/rapm-open-benchmark.md)).

#### Phase 2 — Shared benchmark gate (`M11 v1` — `#47`, `#346`–`#348`)

Before starting the three frontier architectural replications, stand up the common `M11 v1` time-aware evaluation harness (`#346`–`#347`) and run the 6-model gate (`#348`) across EPM, DARKO, LEBRON, PIPM, BPM 2.0, and OpenRAPM (possession MSE, game-margin RMSE/log-loss, and both actual-minutes and projected-minutes views). Every frontier model below must be scored on that frozen yardstick.

#### Phase 3 — Frontier architectural replications (after `M11 v1`)

None of the three frontier models below publish open-source code or complete hyperparameter tables (and LUMA has not yet published a full ARC/LOKI technical paper). Each is scoped as a **faithful architectural replication** under BIL's `Documented / Inferred / Experimental / Original / Unknown` discipline with explicit timeboxed exit gates and 16-GB Apple Silicon compute budgets—never reverse-engineering undisclosed constants or training on published ratings:

- **xPM (`M11a` — `#350`):** Replicate the `xpmhoops.com` public-data predictive architecture—extending M10 luck adjustment to 100% FT, 100% 3PA, and 25% 2PA expected makes; time-decayed ridge RAPM with explicit score-margin, garbage-time, and intentional-fouling controls; ~20 box rates plus age, height, draft position, and experience priors (reusing `#307` `RookieAttributes`); direct out-of-sample future-margin weight tuning; rolling 90-day box / 60-day plus-minus in-season refreshes; and roster-overlap / back-to-back (`−1.7`) game-forecast adjustments.
- **PULSE (`M11b` — `#357`):** Replicate CourtSignal's two-layer architecture in bounded stages—**Season PULSE** (walk-forward player-grouped cross-fitted 0.4 Ridge + 0.2 LightGBM + 0.2 XGBoost + 0.2 CatBoost box/shot-location prior into stint RAPM) and **Current PULSE** (rolling 3-season box prior + chronological stint-level Kalman filter tracking dynamic lineup deviation with MLE-tuned drift, directly testing stint-level Kalman filtering against M9 DARKO's stat-level Kalman + decayed ridge).
- **ARC / LOKI (`M11c` — `#362`):** Replicate LUMA Basketball Research's possession-scarcity framework—**ARC** (decomposable Shot Value + Possession Value Expected Box Value Prior Bayesian RAPM from public PBP/shot charts) and **LOKI** (action-level expected value blended inside RAPM plus covariant subskill aging, time decay, and team context). Sequenced last so any newly published LUMA technical paper can be incorporated and so its action-valuation and decomposition primitives flow directly into R4 (`M12`).

#### Explicitly dropped as standalone replications

To keep R2 focused on distinct, verifiable technical paradigms, the following historical/proprietary models are **excluded** from the standalone replication queue:

- **RPM (ESPN):** Proprietary, underwent an opaque post-2019 rebuild, and is discontinued; original Engelmann RPM math is already represented by R1 EPM / prior-centered RAPM.
- **xRAPM:** Core box-prior RAPM formulation is redundant with R1 EPM, M10 LEBRON, and M11a xPM.
- **RAPTOR and PREDATOR (FiveThirtyEight):** Discontinued, closed training weights, heavy dependence on fragmented/restricted player-tracking feeds, and superseded in predictive utility by DARKO, EPM, and xPM.

Every replication gets a written methodological specification, versioned code, strict point-in-time validity, independent outcome benchmarks and gaps report. Do not train, select, tune or calibrate one model onto another metric's published outputs.

### R3 — Comparative research

Run in two stages under `M11` (`#47`):

1. **`M11 v1` (`#346`–`#348`, after `M10d`):** Establish the shared, leak-free comparative evaluation protocol and harness (`#346`–`#347`) and run the 6-model gate (`#348`) across EPM, DARKO, LEBRON, PIPM, BPM 2.0, and OpenRAPM using identical snapshots, cutoffs, cohorts, and both actual-minutes (diagnostic) and pregame projected-minutes views.
2. **`M11 final` (`#349`, after `M11c`):** Extend the identical benchmark across all **9** models (adding xPM, PULSE, and ARC/LOKI) to study where methodologies agree and diverge across offense vs. defense stability, rookies/low-minute players, age/role, uncertainty, lineup interactions, tracking value, model responsiveness, error correlations, and transport to game forecasts.

### R4 — Original Basketball Intelligence model

Use the [BIL v1 research contract](research/m12-contract.md) for prediction clocks, matched controls, budgets and decisions. The [M12 issue plan](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/48) begins with a separately graded role-based minutes experiment. An integrated game claim requires its own future cohort.

The [next research proposal](research/post-m12-roadmap.md) prioritizes time-correct training, full live comparators, defensive opportunities, action credit, availability and a controlled ML benchmark. The [code audit](research/post-m12-evidence.md) and [sports research review](research/post-m12-transfer.md) explain the order and reasons to stop. These are proposed experiments. Implementation and enrollment have separate authorization gates.

Keep the full ten-arm ensemble as the incumbent. A prospective game claim must beat both it and its matched-minutes version under the [registered criteria](research/m12-preregistration-issue-572.md). Player forecasts and other outputs require separate decisions on fresh evidence. Agreement with proprietary EPM is diagnostic only and never a training, tuning or adoption target.

### R5 — Product and applications

Potential outputs: public player-impact dashboards; skill histories and comparisons; lineup and trade scenarios; team-rating and minutes forecasts; game and season simulations; explainable model outputs; research reports; eventual sports-market predictive evaluation using timestamp-correct odds and realistic costs.

**No deployment of a market-optimized product until independent predictive validation and relevant data-use review.**

## 9. Project management

| Milestone | Deliverable |
| --- | --- |
| M0 | Research foundation |
| M1 | Validated historical data |
| M2 | RAPM baseline |
| M3 | SPM prior |
| M4 | Estimated Skills |
| M5 | Integrated EPM-style v1 |
| M6 | Tracking-enhanced replication |
| M7 | Fidelity and validity research release |
| M8 | Daily model |
| M9 | DARKO replication |
| M10 | LEBRON replication |
| M10b | PIPM replication |
| M10c | BPM 2.0 replication |
| M10d | OpenRAPM replication |
| M11 (v1) | Shared cross-model benchmark harness (EPM, DARKO, LEBRON, PIPM, BPM 2.0, OpenRAPM) |
| M11a | xPM architectural replication |
| M11b | PULSE architectural replication |
| M11c | ARC / LOKI architectural replication |
| M11 (final) | Full 9-model comparative benchmark and ablation synthesis |
| M12 | Original Basketball Intelligence v1 |
| M13 | Public platform |

Initial engineering work should be small, reviewable PRs with hypothesis, evidence tag, test results, measured performance and documented assumptions. Maintain a decisions log and negative experiment log.

The [GitHub milestones][live-milestones] and [issues][live-issues] track execution. The [initial backlog](INITIAL_BACKLOG.md) retains the original planning IDs. As of the 2026-11-23 reconciliation, [#1–#6][closed-foundation] are closed. The 1,290-game pilot and its external verification are on `main`. The [1,292-game adjudication][pilot-adjudication] was merged into a feature branch. [Issue #19][pilot-merge] tracks bringing it to `main` and verifying the resulting build before constructing the historical RAPM input.

- Use GitHub’s **Blocked by** relationships only for true prerequisites: inputs or code a task cannot start without. Milestone order alone is not a prerequisite. For example, box-score features and Estimated Skills do not need RAPM, so they can run alongside M2. Start a task once those prerequisites are complete. If an issue closed without delivering its prerequisite, update the affected dependencies before starting that work.
- Apply one **complexity** label. Low is a bounded task with a straightforward verification path. Medium involves meaningful integration or multiple components. High carries substantial research, data or cross-component uncertainty. Split a high-complexity issue into smaller issues before starting it.
- Apply one **state** label and update it as work moves from **not yet started** to **in progress**, **in review** or **done**. Dependency readiness is visible separately from progress.
- **Scope: optional** marks a tracked extension outside the core exit gate. **Scope: roadmap** marks a future-program deliverable that needs separate authorization. Decompose those deliverables further after the relevant feasibility review. **Scope: provisional** marks placeholder acceptance criteria for later R1 work. Rescope those issues when the preceding milestone gate closes.
- Each research issue states what result would falsify its hypothesis or show the task is infeasible.

[live-milestones]: https://github.com/andrewcukierwar/basketball-intelligence-lab/milestones
[live-issues]: https://github.com/andrewcukierwar/basketball-intelligence-lab/issues
[closed-foundation]: https://github.com/andrewcukierwar/basketball-intelligence-lab/issues?q=is%3Aissue+is%3Aclosed+label%3A%22state%3A+done%22
[pilot-adjudication]: https://github.com/andrewcukierwar/basketball-intelligence-lab/pull/17
[pilot-merge]: https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/19

## 10. Definition of success

**R1 minimum:** Independently reconstructed RAPM + SPM + Estimated Skills + informed-prior RAPM, with reproducible expected offense/defense/total estimates, historical cutoffs, data quality tests and predictive evaluation. No EPM-label training.

**R1 strong:** Broad historical coverage, defensive tracking, Actual EPM analogue, daily snapshots, meaningful external fidelity checks (if permitted), extensive ablations and published replication report.

**Long term:** Credible independent replications across BIL's 9-model R1/R2 roster (EPM, DARKO, LEBRON, PIPM, BPM 2.0, OpenRAPM, xPM, PULSE, ARC/LOKI); reproducible shared benchmarks; a demonstrably improved original model; a useful continuously updated basketball intelligence platform.

## 11. Primary references

- [Dunks & Threes: EPM methodology](https://dunksandthrees.com/about/epm)
- [Dunks & Threes: EPM](https://dunksandthrees.com/epm)
- [Dunks & Threes: metric comparison](https://dunksandthrees.com/blog/metric-comparison)
- [DARKO](https://www.darko.app/about)
- [LEBRON introduction](https://www.bball-index.com/lebron-introduction/)
- [PIPM introduction (Goldstein, 2018)](https://fansided.com/2018/01/11/nylon-calculus-introducing-player-impact-plus-minus/)
- [PIPM luck-adjusted ratings (Goldstein, 2018)](https://fansided.com/2018/01/08/nylon-calculus-calculating-luck-adjusted-ratings/)
- [Basketball-Reference BPM](https://www.basketball-reference.com/about/bpm2.html)
- [OpenRAPM](https://github.com/bbstats/openrapm)
- [XPM Hoops](https://xpmhoops.com/)
- [CourtSignal PULSE](https://courtsignal.net/)
- [LUMA Basketball Research (ARC / LOKI)](https://lumahoops.org/)
- [Hoop Impact Bench](https://hoopimpactbench.org/)
- [NBA Data (Ramiro Bentes)](https://github.com/ramirobentes/nba_data)
- [pbpstats](https://pbpstats.readthedocs.io/)
- [nba_api](https://github.com/swar/nba_api)
- [Engelmann RAPM](https://github.com/jerryengelmann/RAPM)

**First implementation priority:** M0, then one-season validated data, then a correct RAPM baseline. Everything else follows from reliable evidence.
