# Agent run: xPM pre-v3 hygiene (#473)

- **Date:** 2026-12-09
- **Status:** Awaiting review and merge
- **Related issues:** #473 (follow-up to PR #472: #462–#465)
- **Branch:** `claude/issue-473-xpm-pre-v3-hygiene`

## Objective and authorized scope

Clean up the residual items from the review of PR #472. The maintainer asked for this issue directly, although it is labelled `scope: optional`. No freeze is made and no 2023+ outcome is read.

## Work completed

- **`stack.fit_recursive`.** A target season with no Gram (2011, 2013 and 2017 have no canonical rows) now carries the previous ridge parent forward instead of re-solving on identical data. Test added.
- **`validation.b2b_head`.** Raises on a non-finite B2B term. Test added.
- **`test_committed_v2_freeze_record_matches_the_squash_commit`.** Also checks the six git-tracked `inputs_sha256` files at `4278667`. All match.
- **`xpm-stack.md`.** The Status line links the v4 and v5 JSON files. The v5 section has a correction note on the grid. ADR-0063's threshold sentence is updated.
- **Item 3 (v2/v3 record alignment).** Not bundled with a v3 freeze, so it is deferred as the issue allows. A comment above `VERSION` in `validation.py` lists what to align before `freeze`.
- **Scratch file.** Removed the untracked `docs/agent-runs/2026-12-09-issues-462-465-swarm-blocked.md` from the main checkout. It was the superseded blocked-run note and was never committed.

## Key decisions and discoveries

- **The carry fix shifts the v5 grid but changes no outcome.** I reran selection on the same pre-2023 Grams with the old and new code. The old code reproduces `xpm-stack-v5.json` exactly. The new code changes the κ > 0 cells:
  - MSE by up to +0.07;
  - responsiveness by up to 0.01;
  - some stability flags at κ ≥ 10.
- **Still unchanged:** every unstable arm has no admissible strength, and `w2-0` and `stack-poss` are still not regularized. The ADR-0063 thresholds move from 0.355 and 0.128 to 0.356 and 0.122.
- **No rebuild.** v5 ratings are unaffected (κ = 0 for every arm), so I documented the shift instead.

## Verification performed

| Check | Actual result |
| --- | --- |
| `pytest -q` | 1,514 passed, 4 skipped |
| `ruff check .`, `ruff format --check .`, `mypy src` | Pass |
| Code-hash freeze drift | Unchanged from `origin/main`. The only hashed doc touched, `xpm-stack.md`, already differed from v2 after #472 |
| Old-vs-new selection on cached pre-2023 Grams | Outcomes identical; old code reproduces the committed v5 grid |

## Next actions

- Before cutting `xpm-freeze-v3`, align the `validation.py` constants and the `record()` text (see the comment above `VERSION`), and hash ADR-0063.
- Rebuild the stack at the v3 freeze commit; do not bind `xpm-stack-v5`. Its `parameters.json` selection grid was made at `755d100` and would not be reproduced by the code after #473. Its ratings would be the same, because every arm uses κ = 0, but a rebuild keeps the record and the code consistent.
