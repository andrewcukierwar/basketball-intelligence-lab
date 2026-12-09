# Agent run: BPM rating v4 corrections from the cross-model review (#414)

- **Date:** 2026-12-08
- **Status:** Merged: PR #423, squash `3b7e900`. Freeze and rescore followed in PR #435 (`e69aad6`).
- **Related issues:** #414 (parent #335; related #339, #403, #348); PR #415 (Gemini's review addendum, merged before this branch)
- **Branch / commit / PR:** `claude/issue-414-bpm-rating-v4`; build commit `da8242d`; PR #423 (Refs #414; #414 closed by PR #435)

## Objective and authorized scope

The maintainer asked the lead to continue the BPM 2.0 revisions from Gemini's independent review (#414 and its comments on #339 and #403) while #360 is blocked. In scope:
- the two confirmed code defects;
- verifying the S8 formula items against Myers' full text;
- doc hygiene;
- a versioned `bpm-rating-v4` build.

Out of scope here:
- `bpm-freeze-v2` and any rescoring. #414 sequences these after the #403 harness fix.
- The #339 published-value audit table. #339 requires a manually checked or maintainer-supplied table; agents may not scrape Basketball-Reference.

## Work completed

- **PR #415 reviewed and merged.** Gemini's docs-only bias² + var_mse addendum was reviewed by the lead (a different model family). I updated its branch to main, waited for green CI, and merged it. One nonblocking wording issue was corrected here: it compared de-biased `var_mse` against `team_daily`'s total MSE.
- **`rating.py`:**
  - two-sided L̄ (`LEAD_SQL`);
  - `ASOF_CUTOFFS_SQL`, which adds the day after the last regular-season date;
  - contract `bpm-rating-issue-414-v4`.
- **`validation.py`:**
  - `fit_through` = snapshot cutoff − 1 day, no longer day − 1;
  - docstring fixed (the head is lag-1 `recent:30`, not same-day).
- **Tests:**
  - L̄ expectations, including the league sum being exactly 0;
  - a new post-season cutoff test showing the final day's minutes enter the last cutoff;
  - the BPM and xPM freeze-record tests now verify those records against their own freeze commits, and skip on shallow clones.
- **Single S8 re-read** (robots-checked, one request) and findings in `bpm-methodology.md` §1. There are also amendments in §2 (cutoffs) and §3.6 (L̄).
- **`bpm-rating.md` v4 block and the `bpm-rating-v4.json` summary.** Stale statuses fixed in the two #338 handoffs.

## Key decisions and discoveries

- **The 120% team-rating multiplier is not part of BPM 2.0.** The full S8 text has none; it is a BPM 1.0 feature. Gemini's item 3.1 is not a defect.
- **B remains Unknown.** S8 publishes only the worked example's "34.9 adjusted to 30.4". Spec §3.5 and §6 forbid choosing B to reproduce the LeBron cell, so the +0.51 LeBron gap is a registered unknown, not a formula bug.
- **OBPM AST shows one value (0.476).** Unknown 2's constant reading is confirmed.
- **Freeze consequences.** Changing `bpm/rating.py` and `bpm/validation.py` makes `bpm-freeze-v1` and `xpm-freeze-v1` historical, because xPM's frozen validation imports `bpm.validation`. Both records still match the code at their freeze commits, and their tests check exactly that. `check_freeze` now refuses to rescore either at HEAD. That is the intended behavior: a rescore needs a clean-tree replay at the freeze commit, or a new freeze.
- **Effect size.** Across player-seasons with at least 1,000 minutes, mean |Δ BPM| is 0.016 (max 0.022). League-mean L̄ moved from −0.50…−0.64 to 0 (possession-weighted). The 2023–24 post-season cutoff now sees 593,750 minutes, up from 586,500.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | 1418 passed, 3 skipped |
| `ruff check`, `ruff format --check`, `mypy src` | Pass |
| Build `bpm-rating-v4` | 61.5 s, invariant 5.3e-14, manifest `caf5dcf7…`, commit `da8242d` |
| v3 → v4 comparison | Described above (descriptive clock, `bpm2`) |
| Independent review | Opus (high effort) approved PR #423 with no blockers, and an independent cross-model review followed (#430, #431) |

## Blockers and remaining risks

- `bpm-freeze-v2` and the rescoring wait for #403. Until then, the published #338 verdicts remain v3 / freeze-v1 results.
- `pipm-rating-v2` keeps the old final-cutoff convention, which matters for parity in #348.
- The #339 published-value audit still needs a maintainer-supplied or manually checked table.

## Next actions

1. Run the independent review of this PR, then wait for CI and merge.
2. After #403: write `bpm-freeze-v2` for v4, rescore, and report the v4 results beside v3.
3. The maintainer decides how #339's audit table is sourced.

## Post-merge note (#431)

The guard against an empty `tg` in `ASOF_CUTOFFS_SQL` (`rating.py`) is a documented no-op for now. With an empty `tg` the `UNION` emits a single `NULL` cutoff, which cannot happen on real seasons. Editing `rating.py` would change its SHA-256 against the `bpm-rating-v4` manifest and `bpm-freeze-v2`. Add `HAVING max(gdate) IS NOT NULL` and a synthetic test with the next rating build.

