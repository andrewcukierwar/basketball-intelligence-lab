# Agent run: LEBRON upstream fixes (#382)

- **Date:** 2026-12-05
- **Status:** Completed
- **Related issues:** #46, #314, #315, #316, #318, #381, #382
- **Branch / commit / PR:** `claude/issue-382-lebron-upstream-fixes`; PR #388.

## Objective and authorized scope

The maintainer asked for the new LEBRON issues from the Gemini review to be worked autonomously. #382's acceptance criteria:
- Re-score prior seasons under the current parent, with a multi-season lookback.
- Fix the ridge's collinearity and α scaling, and smooth the Day-2 values.
- Add team-appropriate opponent padding and run the model-row p̂ sensitivity on development folds.
- Tests.
- Falsification: does aligned role padding (ii) beat (i) and (iii)?

## Work completed

- **Builds.** Every fix is an Experimental build behind `--aligned`, or a separate module. The defaults, the frozen v3 builds and the #317/#318 reference are unchanged (project plan rule 3). The new builds follow the existing `--hard-roles` ablation pattern.
  - **`roles.py`:** `rescore_window` and `--aligned`. As-of priors come from the latest season in the parent window, re-scored under parent *s*. The build writes `rescored.parquet`.
  - **`box_prior.py`:** `--aligned`. It pools re-scored memberships for the X fit and the as-of μ_k. `fit_ridge(..., aligned=True)` normalizes weights to sum 1, over a 1e-5 to 1 grid without 0, and drops `pts` from the offense ridge. Per-36 pace, GS% and centering are padded early in the season (`_padded_center`).
  - **`luck_sensitivity.py` (new):** team-level X estimated on 2004–23 box logs, plus model-row p̂ (as-of and season). It rebuilds and checks #314's columns from the attempts files.
  - **`upstream.py` (new):** the development comparison, on #381's forecast design.
  - **`rapm.PriorTable` and `penalty.forecast`:** optional parameters, with unchanged defaults.
- **Tests (+13):**
  - Roles: re-scoring basis and lookback.
  - Box prior: aligned ridge invariance under duplicated rows, the offense inputs without `pts`, and early-season centering and pace.
  - Luck: ownership edge cases (`OWNED_SQL`), `POSSESSION_SQL` sums and empty rows, team stabilization, model-row and team-X strictness.
  - Upstream: helpers, the fixed design, `PriorTable` variant aliasing and the forecast defaults.
  - Luck: infinite team X becomes SQL NULL.
- **Docs:**
  - `docs/research/lebron-upstream.md` and its JSON.
  - New sections in `lebron-roles.md`, `lebron-box-prior.md` and `lebron-luck-adjustment.md`.

## Key decisions and discoveries

- **Builds.**
  - **Roles v4:** descriptive output and parents are byte-identical to v3. 7,368 more as-of rows have a prior.
  - **Aligned ridge:** with `pts`, offense chose the grid's lower edge (effectively OLS) and kept the negative fg2%/ft% weights. Without `pts`, it picks α = 0.01 and every shooting weight is positive, at a small cost in offense fold RMSE (1.38/1.29 against 1.36/1.23). Defense picks 0.1.
  - **`2026` defensive prior SD:** 0.42 versus v3's 0.44. #382's comparison with boxDLEBRON's 1.00 is not explained by α scaling.
- **Luck.**
  - **Team X:** about 4,023 FTA and 4,117 3PA.
  - **Model-row p̂:** removes most of the season-clock level shift (from −1.0 to −0.1 per 100), and its spread across teams falls from 0.31–0.66 to 0.19–0.49.
- **Development forecasts.**
  - **Alignment:** no detectable change for `classic`; `2026` is 0.2–0.3 worse, most likely from dropping `pts`.
  - **Role padding (ii):** beats (i) and (iii) for `classic` everywhere, and for `2026` in the first two weeks. For `2026` in 2020–23, aligned (i) beats (ii) (−0.18), the direction of #318's 2023–26 result. Removing drift does not rescue (ii) outside the opening weeks.
  - **Team X:** neutral.
  - **Model-row p̂:** about 0.1 better in 2020–23 for both configurations.
- **Not done.** GMM tempering (#382 mentions it as context). It is a separate method change, recorded in `lebron-roles.md`.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | 1178 passed, 3 skipped |
| `ruff check .`, `ruff format --check .`, `mypy src` | Pass |
| Builds | Roles about 75 s; box prior 35 s; luck sensitivity 6 s, with #314's columns rebuilt to 2e-15 |
| `python -m bil.models.lebron.upstream` | 1,092 s after the review fixes (first run 1,669 s); wrote `lebron-upstream-v1.json` |
| Default-path replay | Roles and box prior rebuilt with default options: `outputs_sha256` and constants identical to v3 |
| Independent review | Fresh Opus subagent, high effort. One blocker: the aligned ridge left the `pts` collinearity in place (α at the grid edge). Fixed by dropping `pts` from the offense ridge; builds and comparison rerun. A focused re-review found no blockers; its wording note was applied. Non-blocking points taken: a distinct roles contract, sensitivity digests in the JSON, a stricter rebuild check, a game-identity check, team X disclosed as not as-of, wording, the SD definition, the test count and four tests. |

## Blockers and remaining risks

- **Hashes.** `rapm.py`, `roles.py` and `box_prior.py` change, so their `code_sha256` no longer matches the v3 manifests. The default code paths are unchanged.
- **Test seasons.** The 2020–23 seasons were also used in #317's λ selection and #381's α choice.

## Next actions

- Review and merge.
- A maintainer decision on a v3 reference. Candidates from #381 and #382: fixed α, a recent level, and model-row p̂.
- #384 (experimental scaled boxPIPM).
