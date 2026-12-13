# Substitution-split possession v1 results

Historical results from the original run. See the [December audit and corrected results](m12-data-remediation.md) for the current evidence and artifact paths.

The split table recovers lineup exposure for accounting. Keep the frozen
single-lineup RAPM baseline. The full-possession comparison improved, while
the stable and playoff intervals missed the [registered gate](stint-split-possession-spec.md).

**Closure note (spec v1.1, 2026-12-13, #484):** the Development RAPM table below
is the original run and is retained as the historical record. For the current
verdict see the disposition-controlled corrected replay in the
[December audit](m12-data-remediation.md) and the Final verdict / AC3 sections
of the [specification v1.1](stint-split-possession-spec.md): full −0.605
[−1.145, −0.069], stable −0.297 [−0.906, +0.287] (gate fail), playoffs −0.407
[−2.518, +1.796] (gate fail); AC4 recorded negative/inconclusive, falsification
not triggered. Accounting figures below were re-verified read-only at closure
(5,705,050 segments; 4,648,737 possessions; 776,193 zero-weight segments holding
241,548 segment FTA in the pinned stored weights).

## Accounting across 19 seasons

There are 5,705,050 segments across 4,648,737 accepted possessions. The frozen
baseline has 4,038,031 model rows. Each accepted possession's segments cover its
event sequence and sum to one possession unit. The exported stint and score
ledgers match the canonical inputs row for row. The independent pilot rerun found
zero violations across 26 checks per Gold season and 28 for Silver, including
accepted game scores, box plus/minus, and player minutes within the pilot clock
tolerance. Of the accepted control points, 5,079,471 match a possession
segment and 10 have canonical score credit outside the destination
possession’s segment overlap. The score ledger also retains 28,447 unassigned
dead-ball points and 1,306 unresolved points.

The attempt ledger contains 1,150,622 FTA and 1,260,829 3PA, versus 1,150,621
and 1,260,825 in the accepted-game team boxes. One team-game differs by one
FTA. Six team-games differ by one 3PA, for a net excess of four. Mixed-lineup possessions account for 529,685 FTA (46.03%) and
128,694 3PA (10.21%). The ledger also keeps attempts outside accepted control
possessions. The stable-row denominator inflated a fixed pooled per-100
numerator by 15.12%. Across seasons this inflation ranged from 14.37% to
16.12%. This comparison uses pooled possession units and does not assert a uniform
player effect.

With season box shooter rates and league fallbacks, holding rates fixed and
expanding the attempt pool moves the unweighted mean of season-level 3P/FT luck
adjustments from −1.00 to −0.29 points per 100. Full-pool values range from
−0.36 to −0.07. Coverage removes most of the selection shift. A negative residual remains in every season. These are descriptive season-box rates, which use the whole
season. The test excludes technical and flagrant attempts from control luck.


| Season | Accepted possessions | Frozen rows | Segments | Mixed FTA | Mixed 3PA |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2004-05 | 236,100 | 203,465 | 286,760 | 31,517 | 4,380 |
| 2005-06 | 238,914 | 205,754 | 289,980 | 31,802 | 4,397 |
| 2006-07 | 237,965 | 204,981 | 289,038 | 31,475 | 4,641 |
| 2007-08 | 240,991 | 209,831 | 290,437 | 29,630 | 4,743 |
| 2008-09 | 240,599 | 209,819 | 289,582 | 29,128 | 4,640 |
| 2009-10 | 242,075 | 211,229 | 291,781 | 29,059 | 4,557 |
| 2010-11 | 239,514 | 208,010 | 291,362 | 29,205 | 4,764 |
| 2012-13 | 237,760 | 206,729 | 289,834 | 26,572 | 5,331 |
| 2014-15 | 244,903 | 211,890 | 301,620 | 28,136 | 6,232 |
| 2015-16 | 248,198 | 215,087 | 305,885 | 28,241 | 6,460 |
| 2016-17 | 248,370 | 215,884 | 305,670 | 27,475 | 7,003 |
| 2018-19 | 256,845 | 223,686 | 316,309 | 27,368 | 8,024 |
| 2019-20 | 225,227 | 195,128 | 279,835 | 23,686 | 7,999 |
| 2020-21 | 229,190 | 200,256 | 282,528 | 22,474 | 7,914 |
| 2021-22 | 256,017 | 223,043 | 316,741 | 25,876 | 9,357 |
| 2022-23 | 256,456 | 224,039 | 316,199 | 26,902 | 8,618 |
| 2023-24 | 255,337 | 223,264 | 315,965 | 25,198 | 8,933 |
| 2024-25 | 254,727 | 221,940 | 317,332 | 25,495 | 10,072 |
| 2025-26 | 259,549 | 223,996 | 328,192 | 30,446 | 10,629 |

## Development RAPM

Ten W2 refits evaluate the split training arm and the frozen single-lineup
training cohort on the same realized lineup exposure. MSE is squared points
per 100. Intervals are paired by game.

| Score cohort | Possessions | Baseline MSE | Δ split minus baseline | 95% CI |
| --- | ---: | ---: | ---: | ---: |
| All accepted | 512,473 | 14,008.53 | −19.20 | [−21.50, −16.99] |
| Frozen stable lineup | 447,082 | 14,113.07 | +2.28 | [−0.16, +4.57] |
| Playoffs | 32,692 | 14,044.11 | −1.12 | [−10.16, +7.74] |

## Reproduce

```sh
uv run --locked --extra openrapm --extra rapm --extra pilot python -m bil.data.stint_split \
  --output data/processed/stint-split-v1-reviewed
uv run --locked --extra openrapm --extra rapm --extra pilot python scripts/stint_split_validate.py \
  --split data/processed/stint-split-v1-reviewed --output /tmp/stint-split-rapm.json
```

Use the same validator with `--accounting` for independent pilot checks
or `--diagnostics` for per-season exposure, attempt, and luck results.
