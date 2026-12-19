# Can a pregame margin model beat 13 RMSE?

**December 19, 2026 · Repository review at 926925db086d82c85912afda78fa49dcc9ba08b0 · M12 research**

## The size of the gap

**Experimental.** I rebuilt the [ten-arm fixture](m12-reference-v1.md) from the private M11 artifacts and reran [the selected v2 game model](m12-v2-game-issue-686.md) with corrected #684 ratings. These are final home minus away points including overtime on identical regular-season games. Lower RMSE is better.

| Exposed sample | Games | Frozen ten-arm | Selected v2 | Reduction in ten-arm MSE needed to reach 13 |
| --- | ---: | ---: | ---: | ---: |
| 2023–24 | 1,230 | 14.005 | 14.020 | |
| 2024–25 | 1,225 | 13.863 | 13.849 | |
| Gold pooled | 2,455 | 13.934 | 13.935 | 12.96% |
| Silver 2025–26 | 1,225 | 14.414 | 14.490 | 18.66% |
| All three, weighted by games | 3,680 | 14.096 | 14.122 | 14.94% |

The combined reference MSE is 198.6943. Getting below 169 means removing **more than 29.69 squared points per game**. A single low-variance season can cross 13 even for a weak model. Show the full schedule, each season and paired improvements. The prior fixed half-blend reached 13.897 on Gold and 14.412 on Silver. Reweighting familiar models alone has little demonstrated upside. No test here can establish superiority on new games.

## What the review covered

**Documented.** Static inventory and import tracing covered all 674 tracked Python files across 338 library modules (238,286 lines), 73 scripts and 263 test files. I checked the shell scripts with Bash, inspected CI, prior experiments and open issues, and traced the critical paths below by hand. This is a risk-based review, with integrated replay of the ten reference arms. It does not re-estimate every historical research artifact or certify every line. Of 323 non-initializer modules, 300 have direct static imports from tests. Sixteen lack a static import path from tests, including refresh capacity/drills and several historical reporting CLIs. Subprocess tests and dynamic loading can cover such modules. Import counts are not coverage percentages.

| Path examined | Finding and consequence |
| --- | --- |
| Capture, normalization, possession reconstruction, lineup/stint accounting, box and tracking features | The [data tiers](../data-sources.md) constrain exposure. Keep #628 and the failed #486 player gate separate. The extended #686 loader counts 16,898 regular games, skips ten without usable orientation, and retains 16,888. Keep those exclusions visible. Use official final boxes for past workload and scoring only. |
| RAPM, SPM, skills, EI, EPM v2, DARKO, LEBRON, OpenRAPM, PIPM, BPM, xPM, PULSE, ARC | The #536 replay checks actual export identities, shared context, projected and diagnostic views. All 452 record checks matched exactly. The 276 recomputations and 216 read-back checks agreed within 3.64e−12. The canonical manifest digest begins `bc9e053b`. None of this licenses external ratings as targets. |
| M12 player history, priors and event models | [#684](m12-impact-v2-issue-684.md) improved on v1 but trailed xPM at possession level. Expanded history hurt the initial rung (#699). Prior-only skill fits, lagged inputs and residual fit cutoffs must travel with any new fold. The current-day appearance flag in rating exports belongs outside forecast features. The v2 config has already used the 2021 and 2022 folds. |
| Game model, schedule, pace, probabilities and simulations | #686 uses an earlier-games-only weekly head with earlier-season probability calibration. The replay matched every scored JSON block. No missing context or pace, 27 stale rating origins. The turnover ablation was inconclusive. [#639](m12-ensemble-teamform-issue-639.md) already rejected a generic form correction. [#648](m12-challenger-selection-issue-648.md) selected no challenger. Test a change in who plays against the strength implied by prior rotations before adding interactions or simulator complexity. |
| Availability, rotations, evidence and identity | #644 lacked usable historical statuses. [#669](injury-backfill-669.md) now supplies them. At the row's printed tip less 30 minutes, 6,149 of 6,150 games in 2021–26 have a report. Eleven games have differing printed tips across reports. Use the first published schedule as a fixed proxy and keep later changes out. Report time is a historical proxy, identity is a retrospective crosswalk, and absence from a list does not certify participation. [#670](../agent-runs/2026-12-16-issue-670.md) is postgame only. |
| Evaluation, calibration and decisions | `availability_489_eval.evaluate` computes closing RMSE over accepted lines and separately scores model arms. A direct comparison needs the intersection. The new market diagnostic must run only after predictions are locked, using the same keys, with the home handicap negated. No external ratings, prices, closing information or actual minutes may inform selection. |
| Live delivery, receipts, refresh and recovery | The existing capture and forecast jobs can fail independently. See the measured failure below. The lean rehearsal produces control evidence. A verdict file in the preregistration is insufficient to produce, independently timestamp or grade challenger forecasts. The v2 game module has no production importer in the static graph. |
| Packaging, tests and operations | CI syncs from the lock including optional numerical libraries. A bare sync can drop dependencies still used by installed jobs. The README's pip description is stale. Keep a separately provisioned runtime, verify it with the same imports as the real process, and check receipts after each origin. Preserve #44 and every running protocol. Large evidence functions (e.g. 1,255 lines in `m12_defense_portable.run_evidence`) mix building and grading. Keep this new fit independently testable. |

The locked baseline passed Ruff lint and formatting, strict mypy (338 sources) and 3,556 tests on Python 3.14.3. Six tests skipped and the existing constant-series correlation test emitted two NumPy warnings.

## Blocking findings

1. **Selection by coverage and loss of warm start.** In `m12_direct_margin_v2.build_examples_v2` lines 1452–55 and 1501–03, a single minutes provider supplies the pool, and missing vectors drop the game. With only recent live vectors there can be fewer than 30 matured games. The fallback has no home adjustment. The CLI explicitly withholds arm D. Keep earlier pure39 training rows and a reason-coded prediction on every scored key. Compare the full ten-arm reference again with the identical minutes. Opus independently flagged the missing consumer, short pool, comparison coverage and exposed folds. Its initial numerical example used the earlier v1-ratings run. The table here uses the reproduced final run.
2. **The existing burn-in cannot pass on the December 14 pin.** The installed #678 plist points to the mutable checkout venv. Its stderr ends at the NumPy import in `team_outcomes`, reproduced by importing NumPy with that interpreter. The isolated locked environment works. The #704 summary for Dec 16–18 exited 3 with **0/28** timely verified seals (13, 3, 12 scheduled), lineup and market presence each 27/28, no lean evidence. The full Dec 16–30 range has 114 games. Even perfect remaining coverage gives 86/114 (75.44%) against 109 required. Preserve the misses, leave enrollment blocked and require a separately authorized future window. No backdated receipts or changed thresholds.
3. **A durable result needs an untouched comparison.** All historical seasons here are development or exposed stress data. Neither live capability nor a future claim follows from a historical win. The January protocol, #170 and #544 stay separate. A new study requires an independent freeze, witnessed inputs, paired forecast receipts and a future window.

## Ordered research plan

**Original.** First preserve the score and the denominator, then recover the missing pregame information. Reserve the pricing comparison for evaluation. Each step delivers a reviewable negative result if the hypothesis fails.

1. Isolate the sealer runtime and quantify burn-in feasibility without installing jobs. Reproduce the baseline and commit an experiment plan before computing new errors.
2. Join complete historical submissions by printed publication at T−30. Reject ambiguity, track fallbacks and test future mutations. Preserve ten-game pure39 and the #170 multipliers as controls.
3. Forecast conditional workloads for returning players and simultaneous absences. Separate minutes accuracy from margin improvement. Test a warm player/context head and a team correction accounting for the rotation that generated prior results.
4. Compare against frozen v2, all original arms, the full ensemble and the full ensemble with the same minutes. Freeze the development decision before Gold and Silver. Report uncertainty and absolute distance to 13 even on failure.
5. Prove input and scoring parity on a replay, measure power and report a go/no-go recommendation for a separate prospective shadow. Keep a failed candidate out of enrollment. Leave unrelated data captures, M13, paid feeds and all deployments out of scope.

## Reproduce #725

Use the [locked environment](../../README.md#development-setup) and private M11 and #684 inputs. Choose a new private output directory. The original fixture under a temporary path had lost its manifest and NPZs, so this audit rebuilt it. The selected-only command omits the unused turnover fits. Use the [full #686 procedure](m12-v2-game-issue-686.md) for the turnover ablation.

```sh
export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 VECLIB_MAXIMUM_THREADS=2
M11="$ROOT/data/processed/m11/issue-349-m11-final"
python -m bil.evaluation.m12_reference --data "$ROOT/data" --benchmark "$M11/m11" \
    --analysis "$M11/analysis.json" --output "$OUT/reference"
python -m bil.evaluation.sub13_baseline --data "$ROOT/data" \
    --ratings "$V2/684/final-r1/ratings.csv" --fixture "$OUT/reference"
```

Here `ROOT` is the data-bearing checkout, `V2` the existing private v2 output directory and `OUT` a separate private directory. Reproduction requires the #536 canonical manifest, the #684 ratings file pinned in the module, verified extended box sources and the context ledger. See [the protocol](sub13-protocol.md) for selection rules.
