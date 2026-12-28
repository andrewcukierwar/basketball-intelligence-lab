# M15 historical development screen · #1005–1007

Branch feat/m15-historical-gaps after 7c3144b0. [Design, results and limits](../research/m15-apex-dev-screen.md). Retained current defaults. Opus 5.6 reviewed rotation and screen logic. Synthetic future-season perturbation test added after review. No enrollment, PR, deployment or frozen input changes.

```sh
root=artifacts/apex-upstream/2026-12-27/refresh-20261227T160806Z
.venv/bin/python -m bil.evaluation.m15_rotation_dev "$root/minutes_v2_2027.parquet"
.venv/bin/python -m bil.evaluation.m15_apex_screen "$root-replay"
.venv/bin/python -c "import duckdb; print(duckdb.connect().execute(open('scripts/m15_pool_audit.sql').read()).fetchall())"
.venv/bin/pytest -q tests/test_m15_rotation_dev.py tests/test_m15_apex_screen.py
```

Only historical rows with season_end 2019–24 selected. Pool audit passed. Rotation rerun reproduced paired means and added intervals. Screen JSON identical across reruns. Initial synthetic decimal type issue fixed by forcing numeric arrays to double. Moved the script into bil.evaluation for standalone pytest discovery. No use of 2026–27 data. Future experiments need separate prospective windows.
