# ADR-0045 regular-season-only sensitivity results

The registered S1 comparison found a small gain in next-season RAPM possession RMSE. The additional seasons made no measurable difference to the four modern negative-control predictions, and opening raw-box SPM agreement worsened when trained on their labels. Keep expanded-fifteen as the registered #169 reference. These results complete the statistical modeling portion of #162. Recovery of the quarantined historical playoff games remains a separate engineering task. [Registration](regular-season-sensitivity.md), [downstream SPM protocol](regular-season-sensitivity-spm.md)

## RAPM chronological tests

The original K365 cap, estimator and penalties were fixed. The runner verified positive kernel weight for each registered historical addition and froze paired predictions and keys before opening the outcomes. Each row below uses the common exposure-filtered scored games. Deltas are regular-18 minus the expanded-fifteen reference, in points per 100 possessions. Intervals resample whole games, with 2,000 draws.

| Contrast and target | Possessions | Games | Δ RMSE [95%] | Δ MAE [95%] |
| --- | ---: | ---: | --- | --- |
| S1, 2015–16 | 215,087 | 1,293 | −0.01485 [−0.02232, −0.00721] | −0.00569 [−0.01367, +0.00228] |
| S2, 2005–06 | 205,753 | 1,308 | −0.00662 [−0.01437, +0.00047] | −0.00227 [−0.00991, +0.00494] |
| S3, 2014–15 | 211,889 | 1,296 | −0.03733 [−0.05297, −0.02107] | +0.00109 [−0.01691, +0.01847] |

S1 reference RMSE was 113.880, so the gain was about 0.013%. The regular-only S1 delta was −0.01587 and the playoff delta was +0.00006 with a wide interval. The playoff RMSE intervals for all three contrasts span zero. S2 playoff MAE increased +0.03170 [0.00348, 0.06128], a descriptive split from 88 games. S3 combines recency and breadth because the reference's last label is 2010–11 and the candidate's is 2013–14. All three comparisons use previously examined outcome seasons.

The N1 latest-label equality test passed at all five modern closing origins, and the four chronological next-season predictions agreed within `1e-9`. The 730-day support cap leaves zero weight for the added seasons on those latest-season labels. The final regular-18 checkpoint used 3,704,862 rows across 18 target seasons.

## Coverage and history-only diagnostic

The registered quarantine remains in force. All four regular-only seasons are in both `no_livedata` and `no_datanba` verification strata, with shared NBA lineage and an ADR-0044 ceiling of T2. Only the verified stable-lineup rows enter any fit. The exact receipts include the full month, offensive-team and pre-possession margin histograms for each contrast. The table summarizes the added row populations.

| Added season | Accepted regular games | Eligible possessions | Largest month, rows | Teams and rows per team | Rows within two points |
| --- | ---: | ---: | --- | --- | ---: |
| 2002–03, diagnostic history only | 1,172 / 1,189 | 188,234 | March 2003, 35,842 | 29, 5,952–6,993 | 48,779 |
| 2003–04 | 1,170 / 1,189 | 185,418 | January 2004, 35,284 | 29, 5,969–6,644 | 47,823 |
| 2011–12 | 979 / 990 | 156,703 | January 2012, 40,868 | 30, 4,910–5,489 | 39,589 |
| 2013–14 | 1,218 / 1,230 | 200,672 | March 2014, 38,796 | 30, 6,145–7,184 | 48,317 |

The registered 2002–03 history diagnostic changed corrected split-half agreement of the 2003–04 target from 0.673 to 0.716 on offense and 0.645 to 0.699 on defense. There were 347 players per side. The diagnostic opened no outcome season, and 2002–03 supplied no SPM targets.

## Downstream SPM

The final regular-18 fit used 7,537 joined raw-box player-seasons, with 1,211 additions. The three added target seasons all met the 0.40 final screen. Corrected offense/defense reliabilities were 0.711/0.674 for 2003–04, 0.739/0.748 for 2011–12 and 0.753/0.675 for 2013–14. Those seasons supplied 377, 412 and 422 training rows, respectively. The three sets of features use regular-season box appearances. Earlier models used their own origin receipts and trained before their corresponding K0 opening dates.

On the frozen K0 keys, regular-18 increased Full agreement RMSE over expanded-fifteen in all three reported metrics. The player-cluster estimates use the same 1,829 player-seasons from 681 players across the four openings.

| K0 dimension | Reference RMSE | Regular-18 RMSE | Δ RMSE [95%] |
| --- | ---: | ---: | --- |
| Offense | 1.64194 | 1.66953 | +0.02759 [0.02290, 0.03176] |
| Defense | 0.97980 | 0.98166 | +0.00186 [0.00115, 0.00268] |
| Total | 1.95808 | 1.98332 | +0.02524 [0.02010, 0.02981] |

The added regular seasons give historical fits measurable kernel support at selected origins, but the gains are small and do not extend to the tested modern openings. K0 measures agreement with its frozen surrogate. Regular-18 had no separately registered modern EI or prospective evaluation.

## Replay pins

RAPM producer and scorer `760ff72d3bc36fb8908dbf983d81d8a28316715d`, protocol SHA-256 `44e541c1e8c0298d1a84319faf6190911b25ad53e00edc4d8c4269bfd7f044bd`. SPM producer and scorer `a5411696c86fbf7676cd2df038ea9187da7ba8a1`, protocol SHA-256 `5f0a604e7adbcaa28686b50980c74f32db39f5ca8e7868cff3a84f3ecfa7eefa`.

| Private artifact under `data/processed/rapm_targets/issue-162-adr45-760ff72` | SHA-256 |
| --- | --- |
| `S1/score.json` | `0a3762c5947f04aab76b043f061221835ecc74a1324ab73f3f86b36c11e4de36` |
| `S2/score.json` | `db4f31078ed6d286ded55ed56282475b7c14ef87864c2de6c6ef85944edecc3f` |
| `S3/score.json` | `f1e3803eb8174984ee9074d68dd3b90a681e3c5fb3aa8ee50b943009a0c9c966` |
| `diagnostic/fit/manifest.json` | `63a37ef40c7641aaf7bc33afbc2eb4bbe0c6a164a01ac9454e92828935228851` |
| `N2022/fit/manifest.json` | `09373a9059c3c920b5855278baf093d012d46060bf548620d6db6409f94beff9` |
| `spm-target-pins.json` | `596a26c1ac734b3db4d02af209c1c27673a9b0d441d9901df3857a9b0fc7a211` |
| `spm-forward-a541169/manifest.json` | `cba6f246c594f53ba7ae7e67b0aee8ec7980303323e0a2f14187b09801e3e440` |
| `spm-forward-a541169/reliability.json` | `14e4343a29298c5ddee42687007418661725c83b682dd67ef19bc403384ea63a` |
| `spm-k0-a541169.json` | `a1112872b4d8d7115a42e9dbb4ffbc7dbfa1c1780a71d49758b1463f393cbcb5` |
