# Issue #230 career RAPM fit checkpoint

- **Objective:** Implement the fit-only phase of #220 under the #215 registration. This checkpoint delivers the sparse fit kernel and synthetic verification.
- **Branch:** `codex/issue-230-career-rapm-fit`, based on the merged registration at `a49a2bf` (PR #229).
- **Work:** Added all seven temporal kernels against a common W2 context and prior. The fit reuses the existing weighted sparse reference and accepts the registered scenario's row eligibility. Career kernels admit earlier approved history without an extra window cap.
- **Verification:** Ruff lint and formatting, mypy and 36 focused tests passed. Tests verify exact W2 fit parity, raw decay and cutoff boundaries, parity against a dense least-squares oracle, and identical as-of snapshot IDs when same-day and future outcomes and player IDs change. The first oracle attempt passed residualized values into a basketball possession API that requires nonnegative points. The direct dense oracle checks the actual residual objective.
- **Pending:** Implement and independently review the pinned loader, per-origin orchestration and bounded selection, resource and archived-baseline parity checks, and forecast receipt emission before running on real data. Scoring belongs to #231. This checkpoint ran on generated data.
