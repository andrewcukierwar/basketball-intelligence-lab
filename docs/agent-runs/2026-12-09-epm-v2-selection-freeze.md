# Agent run: EPM v2 staged selection and freeze (#438)

- **Date:** 2026-12-09
- **Status:** Development selection and freeze completed. Outer validation and the M11 export are not started.
- **Related issues:** #438. Earlier: `2026-12-08-epm-v2-registration.md`.
- **Branch / commit / PR:** `claude/issue-438-epm-v2-runners`, PR #444 (freeze first committed in `a6a9b4f`; final content, renumbered ADR-0062, after the merge with main).

## Objective and authorized scope

Implement and run the preregistered EPM v2 protocol (`epm-v2-protocol.md`, `4caacaf6…`; addendum 1, `6176fee2…`) on pre-2023 folds, then freeze the outcome (`epm-freeze-v2.json`, ADR-0062). The maintainer asked to keep the common row universe in memory so stage 2 takes about 1–3 h.

## Work completed

- **New modules** in `bil.models.epm`:
  - `v2_inputs`: in-memory universe and outcome clock.
  - `v2_run`: staged runner, budgets and #215 anchors.
  - `v2_gates`: #148 Skills reproduction gate.
  - `v2_audit`: input audit and capacity preflight.
  - `v2_score`: stage-1 scorer and 35-cell parity.
  - `v2_select`: stage-2 selection, gate and K0 surrogate guardrail.
  - `v2_stage3`: #218 cold-proxy toggle runner and scorer.
- **Results:** the input audit and the three stage results are in `docs/research/`: `epm-v2-inputs-v1.json`, `epm-v2-stage{1,2,3}-v1.json`, `epm-freeze-v2.json`. ADR-0062 is in `docs/DECISIONS.md`.
- **Private runs** are under `data/processed/epm_v2/stage{1,2,3}-v1`. Index SHA-256 values: `4358a13c…`, `5da2d802…`, `65430cc7…`.

| Stage | Commit | Fits / origins | Wall time | Peak RSS |
| --- | --- | --- | --- | --- |
| 1 | `7cd04f3` | 700 fits | 8.8 min | 4.2 GiB |
| 2 | `5467036` | 4,210 fits / 421 origins | 1.73 h | 4.6 GiB |
| 3 | `4d707b2` | 421 origins | 6.5 min | 3.1 GiB |

## Key decisions and discoveries

- **Decision:**
  - Stage 2 promoted `raw|W5-H365|4000_4000` over the v1 replay: regular −0.870, game and week upper bounds below 0, negative in both seasons, playoff and K0 guardrails pass.
  - Stage 3 promoted the #218 cold proxy on top: −0.122, negative control exact.
  - Skills arms were screened but not selected.
- **Stage 1 vs stage 2:** stage 1 ranked v1 first on the 8 blocks, while stage 2's daily refits favored the decayed five-year window. The block screen only chose penalties per cell, as registered.
- **Caveats:** the stage-2 gate is optimistic by construction (best of 10 finalists). Stage 3 drops #218's floors, as registered in §5.3. Effect sizes are small next to possession noise.
- **Bytecode trap:** a restore after a mutation check, with the same file size within the same second, left a stale `.pyc`. The result was a spurious test failure. Clear `__pycache__` after mutation checks.

## Verification performed

| Check | Actual result |
| --- | --- |
| `pytest -q` (full) | 1452 passed, 4 skipped |
| `ruff check .`, `ruff format --check .`, `mypy src` | Pass |
| #215 raw parity, 35 cells | Pass, max gap 9.5e-11 |
| #215 anchors (stages 1–3) | ≤ 8.2e-14 |
| Skills gate | Pass, gap 0.0 |
| Stage-2 recompute from the archive (independent script and reviewer) | Exact match |
| Stage-3 negative control vs the stage-2 archive | Exact on all untreated possessions |
| Independent Opus reviews: runners, then stage 2/3 code and result | No blockers. Non-blocking findings fixed or listed below. |
| Freeze code-hash drift | No existing module modified, so the drift list is unchanged |

## Blockers and remaining risks

- Deferred review items:
  - an explicit #148 label-closure date assertion in the audit;
  - later-origin lineup poisoning, Skills-arm and `run_stage` publish/budget tests;
  - reporting would-be-treated counts at origins without peer support (stage 3 had zero such origins);
  - unit tests for the scorer `main()` pins (stage-1 finalists, stage-2 result and surrogate digests).

## Next actions

1. Outer validation (`epm-validation-v2.md`, protocol §8): v1 vs `epm_v2` on 2023–25 Gold and 2025–26 Silver through the #347/#403 M11 harness, in all registered views. Report every slice without retuning.
2. Export daily `epm_v2` ratings for #348 (`m11_run --adapter`), keeping `ei_daily` v1 parity.
3. Only after that, run the §9 #225 diagnostic.
