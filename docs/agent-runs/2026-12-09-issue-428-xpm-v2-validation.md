# Agent run: xPM v2 freeze and validation (#428)

- **Date:** 2026-12-09
- **Status:** Awaiting review
- **Related issues:** #428 (parent #350); builds on #425, #426, #427; ADR-0061
- **Branch / commit / PR:** `claude/issue-428-xpm-v2-validation`; the freeze was committed at `ccba48f`

## Objective and authorized scope

Rebuild xPM on the #425–#427 fixes and commit `xpm-freeze-v2` before any v2 2023+ scoring. Run the registered `gt-weight` and `foul-wide` arms and a B2B-matched comparator diagnostic. Score v2 on the M11 harness and report it against v1 without overwriting v1.

## Work completed

- **Builds (private).** `xpm-possessions-v3`, `xpm-rapm-v3`, `xpm-prior-v4`, `xpm-rolling-v4` and `xpm-stack-v4` (adds the `--substitutions gt-weight,foul-wide` frozen-stack mode), plus `xpm-validation-v2/{native,shared}`.
- **Code.**
  - `rolling.run` checks the possessions manifest hash.
  - `stack_run` gains upstream selection and frozen-stack substitutions.
  - `validation` gains the v2 constants, the substitution arms, the B2B-matched pairs (`<comparator>+b2b`, with its head refit on 2021–23) and the v2 freeze record.
  - `report` gains `--freeze`, `version`, `substitution_arms`, `b2b_matched` and the `context_calibrated` view. It still reproduces `xpm-validation-v1.json` exactly when given the v1 freeze.
- **Docs.**
  - Spec §7.2, plus the v4 sections in `xpm-stack.md` and `xpm-features.md`.
  - `xpm-freeze-v2.json`, `xpm-stack-v4.json`, `xpm-validation-v2.{md,json}`, and a pointer at the top of `xpm-validation.md`.

## Key results (Experimental; Gold previously inspected, Silver development-exposed)

- **Mechanism verdicts.** Every v1 Gold mechanism verdict reproduces. γ = 0 again, `overlap-cos` is a Silver-only gain, and demographics show no Gold gain.
- **New sub-form arms.** `foul-wide` is slightly better than `xpm` on possession MSE in Gold and Silver (−0.05); it is a sensitivity only. `gt-weight` is null in Gold and worse in Silver.
- **B2B matched.** `xpm`'s native Gold game advantage over `darko_dpm` and `lebron` loses significance. It stays significant against `ei_daily` and `pipm_classic`.
- **Calibrated shared possession view.** `xpm` − `darko_dpm` is +0.75 [−0.93, +2.44] in Gold and **+2.84 [+0.36, +5.22]** (worse) in Silver.

## Verification performed

| Check | Actual result |
| --- | --- |
| Pre-scoring independent review (Opus, fresh context) | One blocker: stale hashed docs. Fixed, re-frozen and re-reviewed with no blockers. |
| `check_freeze` | `74b44dbe…` at `77a1a8f`. After merging `origin/main` it refuses: ADR-0062 now follows ADR-0061, so the extracted ADR-0061 text gains one trailing blank line (identical after `rstrip()`). The freeze is historical at HEAD; replay at `ccba48f`. |
| v1 aggregate regenerated with the new report code and the v1 freeze | Identical apart from the three new keys |
| `pytest -q`; ruff check; ruff format --check; mypy src | 1465 passed, 4 skipped; clean; clean; clean |

## Blockers and remaining risks

- The `xpm-rapm-v3` and `xpm-prior-v4` manifests record branch commits (`97fa6e2` and `7e8ca61`). Their module hashes equal the frozen code. This is disclosed in §7.2.
- `adr_text` hashes trailing whitespace, so any ADR appended after the last bound ADR makes the freeze historical. A future freeze version should `rstrip()` the extracted section; v2's code is frozen and left unchanged.
- The stability rule still flags the in-season stack after the causal ridge. This is reported, not retuned.

## Next actions

- Review, PR, merge and close #428.
- Possible follow-ups, not authorized here:
  - a development-period study of `foul-wide`;
  - veterans with unknown birth dates get the rookie-mean age (#425 review nit N2).
