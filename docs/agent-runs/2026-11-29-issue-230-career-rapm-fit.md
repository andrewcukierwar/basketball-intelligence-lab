# Issue #230 career RAPM fit checkpoint

- **Objective:** Implement the fit-only phase of #220 under the #215 registration. This checkpoint delivers the sparse fit kernel and synthetic verification.
- **Branch:** `codex/issue-230-career-rapm-fit`, based on the merged registration at `a49a2bf` (PR #229).
- **Work:** Added all seven temporal kernels against a common W2 context and prior. The fit reuses the existing weighted sparse reference and accepts the registered scenario's row eligibility. Career kernels admit earlier approved history without an extra window cap.
- **Verification:** Ruff lint and formatting, mypy and 36 focused tests passed. Tests verify exact W2 fit parity, raw decay and cutoff boundaries, parity against a dense least-squares oracle, and identical as-of snapshot IDs when same-day and future outcomes and player IDs change. The first oracle attempt passed residualized values into a basketball possession API that requires nonnegative points. The direct dense oracle checks the actual residual objective.
- **Pending:** Implement and independently review the pinned loader, per-origin orchestration and bounded selection, resource and archived-baseline parity checks, and forecast receipt emission before running on real data. Scoring belongs to #231. This checkpoint ran on generated data.

## Origin loader and forecast checkpoint

The pinned loader verifies the exact row and pilot manifests, source and game revisions, stable possession keys, ownership exclusions and the registered origin footprints. It projects forecast rows without possession outcomes. Training model points are queried with the strict earlier date predicate and exact keyed join before entering memory. A metadata-only archive audit verified all 22 season projections, all 20 origin footprints and cross-season uniqueness across 27,538 game keys.

The fit-only inner adapter accepts the eight registered regular-season origins. It applies SQL cutoff filtering to the pinned player box inputs, selects only the SPM artifact valid for that origin, runs the complete seven-window, seven-penalty grid and emits an atomic private possession forecast receipt. Synthetic tests exercise the complete origin adapter, join and date isolation, dense solver parity, forecast key alignment, receipt hashes, and selection over common inner outcomes. The 49 focused adapter, loader, selection and box tests passed. No archived outcomes were opened by this checkpoint.

The first archive run still requires the benchmark, incumbent comparison and independent executable review. The external inner-scoring receipt, outer candidate orchestration, official pregame forecasts and total-run resource accounting remain open. This draft preserves the protocol's fit and score separation.

Independent review found that later inner blocks could be launched without the preceding forecast and that a receipt could name a different checkout. The fit adapter now verifies the immediate predecessor's pinned receipt and prediction bytes before opening any later-block input and binds protocol verification to the executing checkout. It also records the W2 context, raw and weighted player-role support, total and Kish weights, support beyond W5, and the effective ridge-to-exposure ratios. The 49 focused tests pass with these changes. Archive benchmark, incumbent replay and total-run resource gates remain required before archive execution.

## Installed-package CI and archive anchor checks

GitHub Actions installed the wheel before testing, which made two tests resolve fixture documents relative to site-packages. They now pass the checked-out repository root explicitly; the real fit entry point still binds provenance to the executing checkout. Added pinned #36 possession and #39 game-margin replay validators with exact cohort and tolerance checks. Synthetic tests exercise both archive formats, duplicate CSV headers, mismatches and corrupted prediction files. Producing and reviewing the real incumbent replay remains pending.

## Inner-run budget and scoring handoff

The inner receipt chain now carries accumulated fit count and fit/preparation wall time and refuses later origins after the registered ceiling. Synthetic checks exercise both accumulation and refusal before source projection. The separate scorer verifies all forecast artifacts and canonical key views before joining any synthetic outcomes. The benchmark and incumbent receipt producers, outer and pregame path, and complete experiment accounting remain pending.

Added a separate capacity probe that loads the largest registered design via an outcome-free projection, supplies seeded generated responses and priors, then measures both career kernels with split penalties. It emits resource and solver diagnostics only. Synthetic verification passed with 37 focused tests across capacity, inner fits, receipts, scoring and replay. This probe does not replace exact incumbent archive reproduction or the actual run's resource accounting.

On 2026-11-30 the independently reviewed capacity probe ran at `9a4b64454a4e3fd35248c3df7d5c1a0cb914877e` against the largest registered origin, 2024-P. Both career fits completed with 3,593,488 training rows in 17.11 seconds at 3,657.19 MiB peak RSS. Private receipt SHA-256 `54298886e49549a438007058318195b98c447f187ae2ef347a40dc2c9a71eed7`. Generated responses and priors were used. Added the separate incumbent possession anchor producer and 38 focused tests passed. The actual archive-anchor parity, incumbent #39 game replay, and full experimental run remain pending.

The Terra-reviewed incumbent possession replay ran at `ecf0ec18dc3058c32634dd6ccf26361feb54e35f`. All 445,204 archived #36 possession predictions matched across ten outer origins. The maximum absolute gap was `2.842170943040401e-14` against the `1e-6` tolerance. Runtime was 25.11 seconds at 2,318.67 MiB peak RSS. Private replay receipt SHA-256 `131cab546132ef4da6277a5725daaba2c9b04fb950e5d9fbfb49c7855c253cac`. Both preflight receipts are stored under the ignored `data/processed/final_rapm_history/issue-230-preflight-v1` directory. #39 pregame replay and the new candidate fits and scoring remain open.

Staged a separate #39 incumbent pregame replay using the as-of W2 ratings from the possession fit path, the pinned #39 game keys and calibration, and date-filtered box minutes and earlier official team results. It does not run the oracle-minutes path. Twenty-two synthetic/archive-interface tests passed. Exact current code needs independent review before running the pinned archive comparison.
