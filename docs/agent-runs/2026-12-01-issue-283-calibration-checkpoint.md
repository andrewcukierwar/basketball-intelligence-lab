# #283 checked-lineage calibration checkpoint

- Branch `codex/issue-283-checked-calibration` from `27e10ef`. Scope covers the development-only exact-parent fit, standalone pre-tip guard and prospective registration proposal.
- The archived #129 daily-box refit reads only 2023–24 game outcomes from the #36-pinned snapshot, with 1,230 forecast rows per source. It reproduces the archived coefficients within 1e-6 and pins the exact source CSV. The JSON replay SHA-256 is `9698e5a15464e0c40b8b63363ad0c6cafccb26e831b1720f9ca912ebdd2991e6`.
- #129 refreshes the on-court block within a season. This result establishes fit reproducibility but cannot be used for a season-locked box-only prospective candidate. The prospective verifier takes external witness and actual-tip evidence and tests their ordering. No candidate, prospective outcomes or existing #44 protocol changes.
- See the [replay and registration proposal](../research/epm-checked-calibration-protocol.md). Next checkpoint needs a matched pre-registered box-only parent, initial denominator, exact witness integration and a separate scorer. Fresh on-court readiness still needs #167.
