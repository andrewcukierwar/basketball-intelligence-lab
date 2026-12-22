# Do lagged prices add information beyond self-correction? (#788)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** This compares the sealed forecasts of the three registered
runs (#785, #786, #787) on the same 6,140 games. It fits nothing. Each test's result was already known when this page was written.

## Decision

**No.** Earlier closing lines have not been shown to improve v10 beyond what it can learn from its own past misses. BIL Market-Aware is not adopted, enrolled or
promoted. v10 stays as it is (ADR-0095).

| Contrast | Deciding, 2021-22 to 2022-23 | Later, 2023-24 to 2025-26 |
| --- | ---: | ---: |
| **F − E**: Bayesian with lines, minus without | −0.001 [−0.015, +0.014] | −0.005 [−0.014, +0.004] |
| **D − B**: regression with gaps, minus without | −0.005 [−0.017, +0.0004] | −0.004 [−0.007, −0.001] |

Every estimate leans toward lines helping, by 0.001 to 0.005 points on an error of about 13. One of the four intervals excludes zero, in seasons that were not
allowed to decide. Even if real, a gain that small would not matter.

## All eight arms

| Arm | Deciding RMSE | MAE | Log loss | Calibration gap | Minus A | Later RMSE | Log loss | Minus A |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A. v10 | 12.953 | 10.194 | 0.6080 | 0.012 | | 13.706 | 0.5808 | |
| B. Past misses | 12.960 | 10.195 | 0.6080 | 0.013 | +0.006 | 13.700 | 0.5806 | −0.006 |
| C. Past gaps | 12.956 | 10.192 | 0.6080 | 0.012 | +0.002 | 13.696 | 0.5804 | −0.010 |
| D. Both | 12.954 | 10.194 | 0.6080 | 0.012 | +0.001 | 13.696 | 0.5804 | −0.009 |
| E. Bayesian, results | 12.965 | 10.204 | 0.6091 | 0.015 | +0.012 | 13.691 | 0.5804 | −0.015 |
| F. Bayesian, joint | 12.964 | 10.198 | 0.6086 | 0.016 | +0.011 | 13.686 | 0.5800 | −0.020 |
| G. Implied ratings | 13.224 | 10.364 | 0.6213 | 0.022 | +0.270 | 13.849 | 0.5869 | +0.143 |
| H. Context, linear | 12.964 | 10.199 | 0.6085 | 0.014 | +0.010 | 13.695 | 0.5804 | −0.011 |
| H. Context, trees | 12.972 | 10.193 | 0.6089 | 0.019 | +0.019 | 13.700 | 0.5807 | −0.006 |

Calibration gap is the average distance between forecast and actual win rates over ten bins. Bins are weighted by games. No arm beats v10 on RMSE there; a few
differ by a hair on MAE or log loss.

**Missing data.** Every arm covers every game. A game without a line is skipped as evidence, so with no lines F becomes E and D becomes B. The regressions
return v10 unchanged until 200 games are in. G forecasts from its own ratings.

## Is it stable?

| Slice | F − E, deciding / later | D − B, deciding / later |
| --- | ---: | ---: |
| Before January | −0.005 / −0.005 | +0.000 / +0.000 |
| January on | +0.002 / −0.005 | −0.010 / −0.006 |
| v10 margin under 3 points | −0.005 / −0.012 | +0.002 / −0.003 |
| v10 margin of 8 or more | +0.005 / +0.002 | −0.014 / −0.005 |
| Lineup news of 4 or more | −0.024 / +0.023 | −0.007 / +0.002 |

No slice helps both methods in both periods. Of these 20 intervals, only D − B from January on in the later seasons excludes zero.

## Prospective plan

**Recommendation: do not run one.** At the week-to-week noise seen here, reliably detecting a 0.005-point gain would take on the order of 20 seasons of games
(**Inferred**: 80% power, two-sided 5%, from the later-season F − E interval). A single season cannot settle it.

If the maintainer wants one anyway, it needs separate written approval and its own record. It would compare F with E only, on a full future season, with lines
captured live before each refresh and code frozen first. It would stay outside the #783 trial and never feed production.

## Limits

- Every season had been seen before in earlier work, so nothing here is a claim of an edge.
- Lines come from one consensus source, and the archive cannot show whether a publisher corrected an old value.
- This tests lines from **earlier** games. It says nothing about using the current game's price, which remains barred (#789 recorded that as a separate proposal).

Reports: [#785](m12-implied-ratings.md), [#786](m12-bayes-corrections.md), [#787](m12-lagged-features.md). Contract: [ADR-0093](m12-market-aware-contract.md).
