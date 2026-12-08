# Agent run: xPM validation on the M11 harness (#355)

- **Date:** 2026-12-07
- **Status:** Awaiting review
- **Related issues:** #355 (parent #350), #351 (spec), #352, #353, #354
- **Branch / commit / PR:** `claude/issue-355-xpm-validation` from `origin/main` at 71e726a. No push, no PR (not authorized). Code commit `8bf5e50`, **freeze commit `f294cf0`** (`docs/research/xpm-freeze-v1.json`), report commit follows it.

## Objective and authorized scope

Freeze, then score, the preregistered §7 evaluation of the #354 xPM build on the M11 harness (Gold 2023–25, Silver 2025–26), isolate each mechanism by ablation, and publish the report, machine-readable results and an architectural gaps list. No edits to `bil.evaluation`, the frozen model packages or the #352–#354 xPM modules.

## Work completed

- `src/bil/models/xpm/validation.py` (frozen closure): freeze record, `check_freeze`, snapshot export from the stack build, native possession view, native game view (forecast table plus per-layer OLS margin head), comparator game predictions, luck-drift query, `dry`, `score`, `shared`. `src/bil/models/xpm/report.py` (outside the closure) summarizes the run. Tests: `tests/test_xpm_validation.py`, `tests/test_xpm_report.py`.
- `docs/research/xpm-methodology.md` §7.1 and an ADR-0056 bullet record the freeze-time decisions (before the freeze commit).
- `docs/research/xpm-freeze-v1.json`, `xpm-validation.md`, `xpm-validation-v1.json`.
- Private outputs `data/processed/xpm-validation-v1/{native,shared}` (new directory, gitignored): native 40 s and 2.1 GiB peak, shared 74 s and 2.0 GiB peak.

## Key decisions and discoveries

- **`gt-weight` and `foul-wide` not run** (recorded in the freeze as `omitted_arms`): #353 built no such RAPM or M60 arms, and the #354 driver has no fixed-weight substitution mode. Building them is a new fit plus a new driver. Left for a follow-up if wanted; §5 forbids adding forms after the freeze, so it needs its own issue and freeze.
- **−2 game replacement in the shared views** through a wrapper of `m11_inputs.canonical_parquet` (Original; no harness edit). BPM and PIPM comparators keep 0 as in their own validations.
- **Native game head per scored layer**, fit on the b̂ version of that layer (so the `overlap-cos` arm uses its own head), as an Original reading of "one head per arm" in §7.
- **Results (Gold, Experimental).**
  - Possession MSE decisions: the 25% 2PA weight beats 50% and raw but is indistinguishable from 0%; full game-state controls and the demographic prior show no possession gain; the in-season refresh helps clearly (+5.44, `static` worse).
  - Game margin MSE decisions: future-margin tuning beats possession tuning (`stack-poss` +1.02, worse); `overlap-load` fit γ = 0 so it equals `overlap-off`; `overlap-cos` inconclusive in Gold and better in Silver; B2B −1.70 beats off (+1.80) and is indistinguishable from b̂.
  - `xpm` beats `hca` on both metrics, beats `team_daily` on Gold game MSE (inconclusive in Silver), beats `darko_dpm` and `ei_daily` on native projected-minutes margin MSE in both cohorts (in the shared ratings-only view the Gold `xpm` − `darko_dpm` difference is not significant, and `b2b-refit` is indistinguishable from `xpm`, so the native advantage comes from the game layer and its margin head, not from −1.70; `ei_daily` is BIL's R1 replication and says nothing about published EPM), and beats `lebron` on Gold possession MSE.
  - Luck drift is below 0.2 per 100 in 2023–24 to 2025–26.
- `w2-0` and `prior-box` are better than `xpm` on Gold game margin MSE (not their decision metric); `stack-poss` is better on possession MSE (its own objective). Reported, not acted on.
- Observation to check: in the 2021–23 development game view `openrapm` and `ei_daily` had identical margin MSE to two decimals (dry run, in-sample heads). In the scored cohorts they differ, so it was not pursued.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | 1379 passed, 16 skipped |
| `uv run ruff check .` | All checks passed |
| `uv run ruff format --check .` | 765 files already formatted |
| `uv run mypy src` | Success: no issues found in 205 source files |
| `validation dry` (2021–22 only, before the freeze) | Ran in 16 s; exports, native possession, BPM exports, segments, game paths and the −2 wrapper executed |
| `validation score` / `shared` at `f294cf0` | Both ran; `check_freeze` passed; freeze digest `cb1b88a9…36cc` is in `native.json` |
| Doc numbers | `xpm-validation.md` is generated from `xpm-validation-v1.json` by script; only static text (gaps table, selected hyperparameters) is typed |

No independent reviewer has run on this diff.

## Blockers and remaining risks

- Independent review is outstanding (AGENTS.md requires it for material changes).
- The `static` arm differs from `xpm` in more than the refresh (season-ahead snapshots re-centered daily), so its large penalty bundles several effects, as registered.
- The native game view lets `xpm` use a B2B term and its own heads while `darko_dpm` and `ei_daily` go through M11's ratings-only game view, so the native external-claim result partly measures the game layer.
- γ, γ′, the ridge strength and the margin heads touch 2021–23 (development label); −1.70 overlaps the evaluation seasons.
- The optional post-freeze diagnostic against published XPM ratings was not run.

## Next actions

1. Independent review of the diff and of the run.
2. Decide whether to build `gt-weight` and `foul-wide` (new issue, new freeze).
3. Gold-only gains so far (in-season refresh and future-margin tuning hold in Silver too; the luck adjustment vs raw and the 25% weight vs 50% are Gold-led; B2B vs off is Gold-only, Silver +0.73 [−0.84, +2.29], and −1.70 carries the overlapping-constant label). None is an established reproducible gain, and the 25% 2PA weight is not a gain over FT+3PA-only. The maintainer should decide what goes toward M11 final (#349) and M12.

## Post-freeze errata (review round)

An independent Opus review of 71e726a..33401ba required changes. No scoring was redone and no frozen file was edited; `check_freeze` still returns `cb1b88a9…36cc`.

- Added `@needs_source` to the closure test (CI installs non-editable, where `import_closure()` is empty).
- Specification §7.1 says the omitted `gt-weight` and `foul-wide` "fill gaps" and "add no new arm". That is inaccurate: dropping them is a pre-freeze deviation from the preregistration. Building them needs a new issue and a v2 freeze. The specification is hashed, so the correction is recorded in `xpm-validation.md`.
- `validation.py` docstring lines 17-18 say `dry` "never loads a 2023+ outcome"; it should read "never scores". Hashed, so left unchanged.
- `xpm-validation.md` now carries the luck-row wording, the external-claim qualifications, player-count qualifications for year-to-year stability (no common-set recompute), the in-sample development-head note and more gaps rows. It is generated by `scripts/gen_xpm_validation_doc.py`; the JSON now keeps six decimals so intervals do not double-round.
