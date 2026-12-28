# M15 · Direct H2 refits (#1006, #1007)

Branch feat/m15-head-refits. Registered six direct input groups on #1006 before comparison. Run the standalone script from repo root with

```sh
OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 OMP_NUM_THREADS=1 .venv/bin/python scripts/m15_head_refits.py artifacts/apex-upstream/2026-12-27/refresh-20261227T160806Z
```

The archived calendar supplies 2014–15 warmup seasons and the historical H2 design through season end 2024. The unmodified baseline reproduced archived margin and H2 total predictions within 1e-7 on every game from 2016 through 2024. The script temporarily intercepts the runner's head call in its own process, then reuses the input arrays. Each ablation zeroes the relevant design columns and matchup inputs before refitting the ridge and matchup coefficients on earlier seasons only. All attribution ledgers closed. Fixed roster, minute, rating and enrichment inputs preserve the same 3,690 regular-season and 253 playoff games in 2022–24. No current-season observations, market data, production changes or adoption.

| Removed direct inputs | Regular margin RMSE | Regular total RMSE | Playoff margin RMSE | Playoff total RMSE |
|---|---:|---:|---:|---:|
| None | 13.1843 | 18.3255 | 14.7096 | 18.5756 |
| Four Factors including interactions | 13.4944 | 18.5030 | 15.0182 | 18.8150 |
| Nine matchup terms | 13.1840 | 18.3316 | 14.7049 | 18.5587 |
| Screens and deflections | 13.1869 | 18.3282 | 14.7102 | 18.4973 |
| Team offense, defense and pace residuals | 13.1876 | 18.3968 | 14.6696 | 18.6069 |
| Schedule, rest, altitude and travel | 13.2223 | 18.3503 | 14.7041 | 18.5444 |
| Player pressure fields and extra load | 13.1939 | 18.3604 | 14.7588 | 18.6248 |

Removing Four Factors cost 0.31 regular-season margin points after refitting. The earlier fixed-coefficient subtraction cost about 2.04 and answered a different question. Removing all matchup terms moved regular margin RMSE by less than 0.001. The pressure and hustle groups overlap on screens. These exposed comparisons have no multiplicity correction or uncertainty estimates. H2 total is separate from the H4 blend.

First run took 0.75 s for the baseline including feature assembly and 0.23–0.25 s per additional fit using the cached design, excluding initial calendar and forecast reads. Six synthetic checks, Ruff and mypy passed after correcting the test fixture to include all required direct inputs. Full upstream rebuilds remain necessary to isolate rookie priors, rating updates, coaching, injury and rotation effects.

A separate exploratory check for #1005 rescaled start probabilities alone with one multiplier per side clipped at probability one, solving for five expected starts. Brier was 0.026163 vs 0.026734 archived and 0.026080 for the constrained projection. This simpler adjustment explains most of the observed gain on these development games. Its paired difference vs archived was −0.000570 with an approximate Monday-week clustered 95% interval [−0.000648, −0.000493] across 105 weeks. The rescaling benchmark does not enforce opposing-team constraints.
