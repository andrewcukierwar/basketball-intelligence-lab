# Agent run: LEBRON role-padded box prior (#316)

- **Date:** 2026-12-04
- **Status:** Awaiting review
- **Related issues:** #46, #316; uses #315 and #28; feeds #317 and #318
- **Branch / commit / PR:** `claude/issue-316-lebron-box-prior`. The PR is linked from #316.

## Objective and authorized scope

The maintainer asked for the open LEBRON issues to be worked autonomously, one by one, with subagents used only for independent review. #316 asks for:
- the role-padded box prior, with padding variants (ii), (i), (iii) and (iv)
- the classic boxPIPM mapping, and the `lebron-2026` ridge on independent RAPM targets, reported in DARKO M9.4 format
- re-centering with an off switch, and a team-adjustment ablation
- both clocks, with dated parents

## Work completed

- **`src/bil/models/lebron/box_prior.py`:**
  - Inputs: verified box logs, pilot opening lineups for GS%, #315 roles (pinned) and #28 targets (pinned).
  - Padding: S7 padding, and the per-archetype X fit for (ii).
  - Mappings: boxPIPM; the ridge, with fold selection and dated parents.
  - Clocks: a shared core for the descriptive and as-of clocks, with centering, `_raw` columns and the team ablation.
  - Output: Parquet files, a manifest and the summary.
- **`tests/test_lebron_box_prior.py`, 9 tests:**
  - padding, archetype μ, rebuilt points and the boxPIPM coefficients
  - X fitting against the signal-to-noise ratio, and cutoff splits
  - ridge recovery and origin choice
  - centering and team adjustment
  - as-of strictness and append invariance
- **Docs:**
  - `docs/research/lebron-box-prior.md` and its JSON summary.
  - Spec §3.2 records the implementation choices.
- **Private build:** `data/processed/lebron-box-prior-v3/`, manifest SHA-256 `4977940d…4225`. A replay is byte-identical, and v1 and v2 are superseded.

## Key decisions and discoveries

- **`lebron-2026` folds:** total RMSE is 1.70–1.80, against a zero baseline of 2.23–2.29. That is close to DARKO's ridge.
- **Classic boxPIPM:** it ranks players comparably (r 0.54–0.60), but over-disperses against the shrunk labels, so its RMSE is worse than zero. It is not refit, as documented.
- **Padding variants:** they barely differ on the season-level labels of qualified players. #318's as-of test is where padding matters.
- **Fitted X for (ii):** mostly larger than S7's league X. 78 of 5,472 values are at a grid edge.
- **Penalties:** offense chose α = 0 (OLS) on a flat surface; defense chose α = 100. They were chosen on 2021–23 folds and applied to earlier dated parents; this is labeled as development selection.
- **Review round (fresh Opus subagent, high effort):**
  - **Blocker, fixed:** opening-day as-of rows were left uncentered, because no current-season possessions existed yet. A test covers the fix.
  - **Second blocker, from the re-review:** the first fix weighted opening day over the whole season's roster, which is a look-ahead. Centering now covers only that day's players, weighted by their previous-season possessions. A test checks that a returning player who first plays later does not change opening day.
  - **Also taken:**
    - the league μ is recorded on both clocks
    - the full table of dated origins
    - an explicit note that α is not out-of-sample for 2021–23
    - the rationale for using the extended reference
    - disclosures for the weak early parent and the in-sample 2004 parent
    - a same-date isolation test
- **Offense centering shift:** classic grows to +3.7 by 2025, because the boxPIPM intercept is stale.

## Verification performed

| Check | Actual result |
| --- | --- |
| `pytest -q`, `ruff check`, `ruff format --check`, `mypy src` | 1119 passed, 3 skipped; ruff and mypy pass |
| `pytest tests/test_lebron_box_prior.py` | 10 passed |
| Full build | 19 seasons; 487,738 as-of rows; about 30 s |
| Replay into `/tmp` | Byte-identical manifest |
| Independent review | See the PR |

## Blockers and remaining risks

- `lebron-2026` has no prior for 2004–05 or 2005–06, because no target origin closes before 2006.
- Inputs are recorded only for the primary arm (ii). The other arms' inputs can be recomputed from the manifest's constants.

## Next actions

- #317 consumes the as-of priors: `{config}_ii_{side}`, plus the variants for ablation.
