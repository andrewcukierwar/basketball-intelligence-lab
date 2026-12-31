# #1060 — rookie pseudo-boxes (`research/vorp-rookies`)

`project(data, boxes, ids)` in `scripts/vorp_rookies.py` needs regular-season boxes only: exhibitions falsely mark two newcomers as veterans. Possession-weighted ridge fits confirmed 2011–25 debuts (≥300 possessions) using draft strength/first pick, age, body measures, era and latest qualifying NCAA rates. Returns per-100 boxes with Feb 1 age and height. October 12 reconstruction uses pre-cutoff facts from later snapshots, not vintage-certified files. No ratings, exports or network.

Two focused tests and Ruff passed. Local smoke check: 577,610 regular-season rows, 83 finite projections covering 60/60 picks and 76/77 M15 newcomers; 1643789 has only DOB. No forecast accuracy evaluation. Lead to review and integrate.
