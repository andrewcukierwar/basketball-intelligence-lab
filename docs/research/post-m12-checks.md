# Reproduce the December 13 diagnostic checks

Supplement to [the audit](post-m12-evidence.md) at [882d8b6](https://github.com/andrewcukierwar/basketball-intelligence-lab/tree/882d8b61d4c7f29809914d58841c44e35a1d1559). These are read-only checks on existing interfaces and synthetic arrays. No enrollment or model selection. Run each Python block separately from the repository root, with the project environment and `PYTHONPATH=src:tests`. Keep Python assertions enabled. Store temporary files and the private inputs outside Git.

## Parent fit probe

The synthetic future row changes the hyperparameter fit. Its individual box counts remain unavailable at the earlier date in both runs. This isolates the transitive path from the direct date filter. A repaired provider should keep the earlier feature invariant or explicitly report unavailable history under a predeclared rule.

```python
from datetime import date
from test_m12_skills import game, gid
from bil.models.m12_skills import fit_params
from bil.models.m12_impact import WalkSkillProvider, CHANNEL_INDEX

for after in (0, 4):
    rows = [
        game(gid(2018, 1), str(i), "A", date(2019, 4, 1), fg3m=x, fgm=3 + x)
        for i, x in [(1, 4), (2, 0)]
    ]
    rows.append(game(gid(2019, 1), "1", "A", date(2019, 10, 23), fg3m=after, fgm=3 + after))
    p = fit_params(rows).params
    f = WalkSkillProvider(rows, p, selection_map=None).features("1", date(2019, 10, 22))
    print(after, p["fg3_pct"], f.rates[CHANNEL_INDEX["fg3_pct"]])
```

Observed rates were 0.50008972595 and 0.64285714286, with `(half_life_days, k)` changing from `(30, 200)` to `(None, 10)`.

## Matched game replay

Point `DATA` at the authorized data root, `FIXTURE` at the verified [#536 directory](m12-reference-v1.md), `RATINGS` at the [#548 CSV](m12-impact-issue-548.md) and `PACE` at the [#553 CSV](m12-pace-forecast.md) used by the [repaired #570 run](m12-direct-margin-issue-570.md). I checked the historical evidence file SHA-256 `6dc3c354f5a63330affa970deff2b70c78b8b720fa76baffd30a270caa46926c` and used its recorded inputs. Temp paths need not match. The code requires the same input contents. It reuses the scorer, checks key and label parity, then calculates the new intervals and contrasts separately. It does not recreate the underlying ten daily models.

```python
import csv
from collections import Counter
from datetime import date
from hashlib import sha256
import os
from pathlib import Path

import numpy as np
from bil.evaluation.m12_reference import read_fixture, verify_fixture
from bil.models import m12_direct_margin as dm

data, fixture, ratings, pace = (Path(os.environ[k]) for k in ("DATA", "FIXTURE", "RATINGS", "PACE"))
assert sha256(ratings.read_bytes()).hexdigest() == (
    "7cdfb3f46bdbc38cce1037fa72196ba3d3029b5a03c24b8f68b00311dfa06de6"
)
assert sha256(pace.read_bytes()).hexdigest() == (
    "d4e8631500acba4b66696c7c86b1483d6b91407f0e824549544ccefc1f4fdd02"
)
f = read_fixture(fixture)
verify_fixture(f)
g, m = f.games, f.manifest
members = m["weights"]["members"]["all"]
weights = np.array(m["weights"]["game_weights"]["all"])


def stack(view):
    raws = []
    for arm in members:
        head = m["heads"][view][arm]
        assert head["b"] != 0
        raws.append((g[f"{view}_{arm}"] - head["a"]) / head["b"])
    return weights[0] + np.column_stack(raws) @ weights[1:]


assert np.max(np.abs(stack("projected") - g["ensemble_all_projected"])) < 1e-9
oracle = dict(zip(g["game_id"], stack("actual"), strict=True))
ref = dm.load_reference_preds(fixture)
by_season = ref["regular_by_season"]
keys = set().union(*by_season.values())
r, p = dm.load_ratings_csv(ratings), dm.load_pace_csv(pace)
rows, counts = dm.build_examples(data, r, p, keys)
assert {e.game_id for e in rows} == keys and len(rows) == len(keys) == 3680
assert all(e.margin == ref["margin_by_game"][e.game_id] for e in rows)
removed = Counter()
with ratings.open() as file:
    for row in csv.DictReader(file):
        if row["in_prior_evidence_universe"] == "False":
            assert row["appearing_on_origin_date"] == "True"
            removed[row["season_start_year"]] += 1
            key = row["fold_label"], date.fromisoformat(row["origin_date"]).toordinal()
            del r[key][int(row["player_id"])]
masked, _ = dm.build_examples(data, r, p, keys)
assert rows == masked
print(counts, removed)
panel = []
for season, benchmark in by_season.items():
    result = dm.score_fold(
        [e for e in rows if e.season == season], [e for e in rows if e.season <= season], benchmark
    )
    for i, e in enumerate(result.examples):
        panel.append(
            (
                season,
                e.day.toordinal() - e.day.weekday(),
                e.margin,
                result.preds[dm.TEN_ARM][i],
                result.preds[dm.DIRECT_GAME][i],
                result.preds[dm.TEAM_DAILY][i],
                oracle[e.game_id],
            )
        )

panel = np.array(panel)


def report(p):
    _, monday, y, inc, direct, team, actual = p.T
    wk, k = np.unique(monday, return_inverse=True)
    draws = np.random.default_rng(535).integers(len(wk), size=(10000, len(wk)))
    size = np.bincount(k)[draws].sum(axis=1)

    def boot(pred):
        sums = np.bincount(k, weights=(y - pred) ** 2)
        return np.sqrt(sums[draws].sum(axis=1) / size)

    def rmse(pred):
        return np.sqrt(np.mean((y - pred) ** 2))

    print(len(y), len(wk), rmse(inc))
    for arm in (direct, team, actual):
        u = arm - inc
        d, h = np.mean(u * u), np.mean(u * (y - inc))
        a = np.clip(h / d, 0, 1)
        print(
            rmse(arm),
            rmse(arm) - rmse(inc),
            np.quantile(boot(arm) - boot(inc), [0.025, 0.975]),
            d,
            h,
            a,
            rmse(inc) - rmse(inc + a * u),
            np.mean(np.abs(u)),
            np.corrcoef(y - inc, y - arm)[0, 1],
        )


for group in [(2023,), (2024,), (2023, 2024), (2025,)]:
    report(panel[np.isin(panel[:, 0], group)])
```

Each group prints games, weeks, incumbent RMSE. For direct, daily team and diagnostic actual minutes respectively, the columns give RMSE, difference, week interval, second and cross moments, hindsight blend weight and gain, mean absolute movement and error correlation. The last view uses realized participation and the **projected** stack weights after inverting each actual calibration. Never export it to a predictor.

## Local compute check

Fresh process per model on the M4 host with 16 GiB unified memory. Set `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `VECLIB_MAXIMUM_THREADS` and `MKL_NUM_THREADS` to 2. Save the following as a temporary file, then run it once for each argument in the table. The 24,304 × 48 matrix is random. Train on 20,000 rows and check finite output on 4,304. No basketball data or comparative model accuracy enters this test.

| Argument | Installed package version | Fit + predict seconds | Process peak MiB |
|---|---|---:|---:|
| `ridge` | scikit-learn 1.9.1 | 0.012 | 186 |
| `splines` | scikit-learn 1.9.1 | 0.076 | 243 |
| `lightgbm` | 4.7.0 | 0.185 | 208 |
| `xgboost` | 3.4.1 | 0.171 | 211 |
| `catboost` | 1.2.10 | 0.285 | 216 |
| `mlp` | scikit-learn 1.9.1 | 0.432 | 196 |

Single-run feasibility only. Timing excludes imports. RSS includes them and uses macOS byte units. The MLP reached its 20-iteration cap without converging. The spline model is an additive regression prototype. These timings say nothing about full replay I/O, tuning, posterior sampling, GPU training or concurrent live latency.

```python
import platform, resource, sys, time
from importlib.metadata import version
import numpy as np
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler, SplineTransformer
from sklearn.neural_network import MLPRegressor

kind = sys.argv[1]
if kind == "lightgbm":
    from lightgbm import LGBMRegressor

    model = LGBMRegressor(n_estimators=100, num_leaves=15, n_jobs=2, verbosity=-1, random_state=535)
elif kind == "xgboost":
    from xgboost import XGBRegressor

    model = XGBRegressor(
        n_estimators=100, max_depth=4, n_jobs=2, random_state=535, tree_method="hist"
    )
elif kind == "catboost":
    from catboost import CatBoostRegressor

    model = CatBoostRegressor(
        iterations=100,
        depth=4,
        thread_count=2,
        allow_writing_files=False,
        random_seed=535,
        verbose=False,
    )
elif kind == "splines":
    model = make_pipeline(
        SplineTransformer(n_knots=5, degree=3, include_bias=False), Ridge(alpha=5.0)
    )
elif kind == "mlp":
    model = make_pipeline(
        StandardScaler(), MLPRegressor(hidden_layer_sizes=(64, 32), max_iter=20, random_state=535)
    )
elif kind == "ridge":
    model = Ridge(alpha=5.0)
rng = np.random.default_rng(535)
X = rng.standard_normal((24304, 48), dtype=np.float32)
y = X[:, 0] + X[:, 1] * X[:, 2] + rng.standard_normal(len(X))
start = time.perf_counter()
model.fit(X[:20000], y[:20000])
p = model.predict(X[20000:])
assert np.isfinite(p).all()
print(
    kind,
    version(kind if kind.endswith("boost") or kind == "lightgbm" else "scikit-learn"),
    round(time.perf_counter() - start, 3),
    round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20, 1),
    platform.system(),
)
```
