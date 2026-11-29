# Issue #215 final RAPM history audit and protocol

- **Objective:** Establish eligible role and season inputs for final prior-informed RAPM and preregister a matched W2 versus career-history comparison for #220.
- **Branch:** `codex/issue-215-rapm-history`, started from main at `7bd3cc1`.
- **Work:** Added an outcome-free source audit, aggregate input receipt and proposed development protocol. The matched comparison isolates window, decay and penalty with fixed dated raw-box priors and fixed W2 context. It keeps the original W2 reproduction anchor separate from the matched ownership-filtered comparator.
- **Evidence:** All 22 season inputs and five box snapshot years verified. The 20 origin checks found support older than W5 at both candidate half-lives. Accessed no new scored losses, external EPM values or seasons after 2024–25.
- **Verification:** Two independent invocations of the input audit produced byte-identical receipts. Ruff lint and format, mypy, and pytest passed (624 passed, three skipped for missing configured private fixtures, two known NumPy warnings).
- **Next action:** Obtain independent protocol and receipt review. Approve the protocol before starting #220 fit-only implementation. Reuse the matched W2 registration in #223.
