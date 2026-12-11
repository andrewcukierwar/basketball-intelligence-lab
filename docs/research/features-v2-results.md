# PBP and shot-chart feature v2 results

Historical results from the original run. See the [December audit and corrected results](m12-data-remediation.md) for the current evidence and artifact paths.

Keep all v2 feature families available for diagnostics. None passed the
pre-2023 gate for the default R4 feature pack. Chronological xFG improved
shot-level probability scores, while the player and lineup aggregates did
not establish next-season RAPM lift. [Feature contract](features-v2-contract.md)

## xFG probability check

Regular-season scores use located, chart-matched shots. The comparator uses
the earlier training pool's separate 2P and 3P make rates.

| Scored season | Attempts | Brier xFG / comparator | Log loss xFG / comparator | Predicted / observed |
| --- | ---: | ---: | ---: | ---: |
| 2021–22 | 214,770 | 0.22761 / 0.24084 | 0.64589 / 0.67457 | 45.05% / 46.11% |
| 2022–23 | 213,393 | 0.22795 / 0.24125 | 0.64647 / 0.67545 | 45.93% / 47.54% |

All 15 scored pre-2023 seasons improved both metrics. In the two development
folds above, the probabilities underpredicted pooled make rates. Good Brier and log
loss relative to the comparator do not establish exact calibration. The
build reports development scores separately by season and keeps the
2023–26 periods out of the calibration report.

## Predictive lift

The two chronological folds contain 730 player-season observations.
Baseline MSE was 1.07482 for offense and 0.34326 for defense. Values below
are candidate minus box-v1 MSE with paired 95% player-clustered intervals.

| Feature block | Offense Δ and 95% CI | Defense Δ and 95% CI |
| --- | ---: | ---: |
| All | −0.00148 [−0.01865, +0.01486] | +0.00213 [−0.00445, +0.00870] |
| Fouls drawn | −0.00192 [−0.01729, +0.01238] | −0.00123 [−0.00313, +0.00070] |
| Shot quality | −0.00020 [−0.00635, +0.00617] | −0.00104 [−0.00531, +0.00301] |
| Turnovers | −0.00068 [−0.00258, +0.00126] | −0.00005 [−0.00118, +0.00114] |
| Possession context | +0.00260 [−0.00138, +0.00672] | +0.00480 [+0.00071, +0.00957] |

## Coverage and reconciliation

The following counts include regular season and playoffs. The chart count
includes shotdetail attempts in the admitted game universe. Chart matches
require game/event, player, and team identity. Player FGA compares PBP and
box on the common player-game keys. Fouls drawn currently measures linked
actor credits, which is an undercount wherever the feed omits drawn actors
or the event lacks a creditable single opponent.

| Season | PBP shots | Chart rows | Matched | xFG scored | Fouls | Drawn linked | Player FGA box / PBP | Box PFD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2004-05 | 206,518 | 206,518 | 206,518 | 0 | 60,280 | 1 | 206,518 / 206,518 | 108 |
| 2005-06 | 206,224 | 206,224 | 206,224 | 206,206 | 61,803 | 59,401 | 206,224 / 206,224 | 59,610 |
| 2006-07 | 204,623 | 204,623 | 204,623 | 204,607 | 59,433 | 56,997 | 204,623 / 204,623 | 57,155 |
| 2007-08 | 211,231 | 211,231 | 211,231 | 211,210 | 56,734 | 54,692 | 211,231 / 211,231 | 54,874 |
| 2008-09 | 210,582 | 210,555 | 210,555 | 210,555 | 57,130 | 54,993 | 210,582 / 210,582 | 55,174 |
| 2009-10 | 212,093 | 212,064 | 212,064 | 212,064 | 56,590 | 54,549 | 212,093 / 212,093 | 54,719 |
| 2010-11 | 210,058 | 210,030 | 210,030 | 210,030 | 55,920 | 53,611 | 210,058 / 210,058 | 53,808 |
| 2012-13 | 210,307 | 210,274 | 210,274 | 210,274 | 53,036 | 51,223 | 210,307 / 210,307 | 51,458 |
| 2014-15 | 216,795 | 216,769 | 216,769 | 216,769 | 53,887 | 52,345 | 216,795 / 216,795 | 52,582 |
| 2015-16 | 218,263 | 218,101 | 218,101 | 218,050 | 53,965 | 52,216 | 218,263 / 218,263 | 52,456 |
| 2016-17 | 219,708 | 219,511 | 219,509 | 219,483 | 52,896 | 51,193 | 219,707 / 219,708 | 51,386 |
| 2018-19 | 228,924 | 228,924 | 228,924 | 228,919 | 55,324 | 53,647 | 228,924 / 228,924 | 53,791 |
| 2019-20 | 198,838 | 198,838 | 198,838 | 198,834 | 48,086 | 46,607 | 198,838 / 198,838 | 46,803 |
| 2020-21 | 204,328 | 204,328 | 204,328 | 204,321 | 46,039 | 44,660 | 204,328 / 204,328 | 44,863 |
| 2021-22 | 229,347 | 229,347 | 229,347 | 229,340 | 53,198 | 51,351 | 229,347 / 229,347 | 51,599 |
| 2022-23 | 228,054 | 228,055 | 228,052 | 228,032 | 53,059 | 51,294 | 228,057 / 228,054 | 51,537 |
| 2023-24 | 230,163 | 230,162 | 230,158 | 229,973 | 50,331 | 48,533 | 230,161 / 230,163 | 48,698 |
| 2024-25 | 229,339 | 229,338 | 229,337 | 229,167 | 49,436 | 48,031 | 229,338 / 229,339 | 48,232 |
| 2025-26 | 233,012 | 231,873 | 231,869 | 231,734 | 53,450 | 50,821 | 231,873 / 231,872 | 52,201 |
| **Total** | 4,108,407 | 4,106,765 | 4,106,751 | 3,899,568 | 1,030,597 | 936,165 | 4,107,267 / 4,107,267 | 941,054 |

The 2004–05 box PFD field is incomplete despite its non-null schema. Across
1,286 admitted games it records only 108 PFD versus 58,281 personal fouls,
and 1,229 games have positive PF and zero PFD. PBP itself links only one
drawn actor in that season. Treat that season's drawn counts as incomplete.
The other seasons also show source differences, including the Silver playoff
actor-coverage drop. For 2025–26 the 1,140 unassigned team heaves are visible
in the PBP count and excluded from player FGA and zone shares.

The audit receipt retains exact regular/playoff totals, source action-type
counts, and foul-type counts. Pull-ups are absent from the 2004–05 chart
labels and are common by 2025–26. The zone and location model avoids those
raw text labels. The matched zone total falls short of source chart rows
where event identity cannot be reconciled. No later-season calibration
metrics enter the delivered receipts.

Local artifacts live under `data/processed/features-v2-delivery`. The
per-season manifests, `coverage.json`, and `lift.json` bind counts to the
inputs used by the reproducible commands in the contract.
