# Agent run: EPM v2 outer validation, M11 export and the #225 diagnostic (#438)

- **Date:** 2026-12-09
- **Status:** Complete. Awaiting independent review and merge.
- **Related issues:** #438 (second half), feeds #348. Earlier: `2026-12-09-epm-v2-selection-freeze.md`.
- **Branch / commits:** `claude/issue-438-epm-v2-outer`. Addendum and runner at `93c4ef8`; scorer at `660cfc0` and `ed03527`; docs follow.

## Work completed

- **Addendum 2** (`epm-v2-addendum-2.md`, `c4064a56…`). Registers the outer construction before any `epm_v2` outer fit:
  - 2023–25 universes from the #215 registration, plus 2025–26 Silver under the common-universe rule (#138 anti-join recomputed: 0 keys);
  - the priors and daily origins, with a terminal 1 July origin;
  - the `epm_v1_replay` diagnostic arm;
  - the gates, the export format and the week-cluster supplement.
- **`bil.models.epm.v2_outer`.** The daily export of both arms for 2021–26, in canonical Parquet plus `heads.parquet`. It also contains the archive parity gate and the outer v1 gate (`v1-gate`).
- **`bil.models.epm.v2_validate`.** Three commands:
  - `shared`: runs M11 through a native-head loader wrapper, with no harness edit;
  - `supplement`: the week clusters and outer K0;
  - `report`: writes `epm-validation-v2.json`.
- **`bil.models.epm_v2_external_diagnostic`.** The §9 agreement, in a separate module so the lineage guard allows it. The guard was extended to cover it.
- **Docs.** `epm-validation-v2.md` and `.json`, `epm-v2-external-diagnostic.json`, and the ADR-0062 outer-outcome note.
- **Private outputs** (`data/processed/epm_v2/`):
  - `outer-v1/{2021..2025}` and `outer-v1/combined` (the #348 export);
  - `outer-v1-gate.json`;
  - `validation-v1/{m11,supplement.json}`.

## Results (Experimental; Gold previously inspected, Silver development-exposed)

- **Gates.**
  - Archive parity is 0.0 at all 419 archived development origins.
  - The outer v1 gate is 0.0 on 445,204 #129 possessions.
  - M11's EI and DARKO parity errors are ≤ 1.4e-14.
- **`epm_v1_replay` equals `ei_daily`** within 0.01 MSE.
- **Regular-season games.** `epm_v2` beats `ei_daily` in both cohorts and all minutes slots:
  - projected margin RMSE −0.066 on Gold and −0.091 on Silver;
  - log loss and Brier also better.
- **Possessions.**
  - Calibrated: −4.48 on Gold, −3.92 on Silver.
  - Native: −1.77 on Gold, −2.36 on Silver.
  - Primary `context_matched`: −0.43, inconclusive, on Gold; −2.13 on Silver.
  - Gold `context_free`: +0.98. Gold playoffs `context_matched`: +8.47. Both are worse, a level shift from W5-roster centering (#403); playoff `var_mse` is +0.20.
- **K0:** −0.017 [−0.036, −0.0004].
- **§9 diagnostic.** Total r with 2024–25 Expected EPM is 0.884, vs 0.874 for v1. Descriptive only.

## Decisions and discoveries

- **M11 `ei_daily` vs #129.** M11's `ei_daily` (the M9.6 replay) differs slightly from #129's daily arrays: 10% of possessions, maximum 0.29, MSE gap 0.003. The protocol's outer v1 gate therefore targets #129 directly, and M11's `ei_daily` stays the reference. This is disclosed in addendum 2.
- **Loader wrapper.** A first version restored the patched loader from the wrong module. It was caught by a test and fixed before any run.
- **Shared checkout.** Another agent's uncommitted ARC/LOKI edits were present in the main checkout. Work moved to the worktree `bil-wt-438-outer`; the main checkout was returned to that agent's branch, with its edits untouched.

## Verification

| Check | Result |
| --- | --- |
| `pytest -q` (full, at `ed03527`) | 1503 passed, 3 skipped |
| `ruff check`, `ruff format --check`, `mypy src` | Pass |
| Frozen code hashes (`check_freeze`) | No drift; no frozen module edited |

## Next actions

- Independent review, PR, merge, then close #438.
- #348: load `epm_v2` through `native_heads`, or plain `--adapter`. Prefer the calibrated and native views for cross-model reading (ADR-0058).

## Review

- **Reviewer.** An independent Opus review (fresh-context `Explore` agent) of PR #467 at `16bc9c9`.
- **Findings.** It found no code blockers. Its one blocking item was in the docs: the `ei_daily` vs #129 difference promised by addendum 2 §5 was missing. That difference is now in `epm-validation-v2.md` and in the record's `ei_daily_vs_129` field. The regenerated JSON is otherwise identical.
- **Doc fixes applied:**
  - a note that part of the calibrated gain is a level effect;
  - the fall in win accuracy;
  - worse year-to-year stability, with cohort sizes;
  - next-season RMSE for both years;
  - header and timing fixes;
  - a disclosure correcting the addendum's status wording.
- **Native reproduction.** Added as a post-review check (`scripts/epm_v2_native_check.py`): the export plus heads reproduces stage 3 within 2.8e-14 (5,207 possessions, 89 with treated players). A focused re-review of `2313e6a` found no blockers; its three wording and reproducibility notes are applied.
- **Deferred, non-blocking.** These would move code after the scoring commits:
  - assert that `epm_v2`'s gamma equals its own prepared gamma (`v2_outer.py:521`);
  - an end-to-end `export_season` heads test;
  - `OuterUniverse.reveal` / `silver_points` tests;
  - a per-season bound in `season_dates`;
  - `_verify_projection` on Silver.
