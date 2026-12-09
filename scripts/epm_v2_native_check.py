"""Post-review check (#438, #467): rebuild M11's native epm_v2 prediction from the canonical
export (epm_v2.parquet + heads.parquet) and compare it with the frozen stage-3 forecasts.

Usage: PYTHONPATH=src python scripts/epm_v2_native_check.py [DATA_DIR]
"""

import sys
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from bil.evaluation.m11_ratings import canonical_parquet
from bil.models.epm import v2_outer as o
from bil.models.epm import v2_validate as v

data = Path(sys.argv[1] if len(sys.argv) > 1 else "data")
ex = data / "processed/epm_v2/outer-v1/combined"
rec = o.check_freeze()
h = o.config_hashes(rec)
heads = v.load_heads(ex / "heads.parquet")
r = v.with_heads(canonical_parquet("epm_v2", h["epm_v2"], ex / "epm_v2.parquet"), heads)
par = o.ArchiveParity(data, 2021, rec)
with TemporaryDirectory(dir=data / "processed/epm_v2", prefix=".nc-") as t:
    u = o.SeasonUniverse(data, Path(t), 2021, skills_manifest=None)
    worst = 0.0
    n = 0
    for day in ("2021-10-19", "2021-12-25", "2022-02-10", "2022-04-10", "2022-05-20"):
        d = date.fromisoformat(day)
        sc = u.scored(d, d + timedelta(days=1))
        snap = r.days[2021, d]
        off = snap.component(u.rows.offense[sc].ravel(), 0, native=True)[0].reshape(-1, 5).sum(1)
        de = snap.component(u.rows.defense[sc].ravel(), 1, native=True)[0].reshape(-1, 5).sum(1)
        pred = snap.native_level + off - de + u.rows.context[sc] @ snap.native_gamma
        with par._load("stage3", day) as s3:
            ref = s3["prediction"][:, 0]
            treated = int((s3["treated_slots"].sum(1) > 0).sum())
        g = float(np.max(np.abs(pred - ref)))
        worst = max(worst, g)
        n += sc.size
        print(day, sc.size, "treated", treated, g)
print("max gap", worst, "possessions", n)
