# OpenRAPM held-back development donor

This checkpoint advances #342 and #343 on the pinned pre-July-2023 development panels. It estimates a context-only Box Adj line and the two post-fit shrinkage layers. The 2022–23 donor uses 2018–19 through 2021–22 for its box-prior parents. The [methodology](openrapm-methodology.md) and [development adapter](openrapm-development.md) define the source pins and raw-points proxy.

## Fold design and outputs

Assign whole games using the pinned OpenRAPM seed rule. Three repeats each of four and ten folds produce 12 quarter and 30 tenth holdbacks. The box boosters stay fixed across folds. Each fold rebuilds box rates and starters from the remaining games, then refits the season ridge. The quarter holdbacks also rebuild Box Adj context from the remaining games. The upstream random-fold convention passes `row_seasons=1.0` to the boosters. Body listings and median imputation use the capture-bound full-season roster files.

The Box Adj line reads the box prior and eight teammate and opponent prior-context columns. Upstream's held-game rating-line equations carry these inputs through the season ridge. The two roles are fitted jointly after removing attacking and defending team effects, home and playoffs. For this development study, the line uses unit within-team weights and leaves out the shipped role, body and shot-zone columns. Application projects the contextual adjustment onto each team's possession-weighted zero-sum constraint, including for traded players.

The shrinkage fit uses the unadjusted box-prior ridge. Its between-team regression estimates four prior and on-court multipliers on held-back team-games. Its within-team regression fits corresponding player deviations after removing a held-back team-game level. The quarter and tenth sets supply the line used to extrapolate to full-season exposure. The published donor JSON includes both sets of sufficient statistics, column order, fitted values and an exact game-set digest for every holdback. Each fold has its own nuisance controls in the between-team regression.

The decomposition Parquet applies the context-only line to the full donor to verify conservation and emit the box prior, Box Adj, and season ridge components on a positive-good scale. It is a same-donor diagnostic. Another season needs separately eligible donors before these learned coefficients can enter a reference or a predictive comparison.

## Verified replay

The six split repeats each covered 1,292 games and 224,039 stable-row possessions. The decomposition contains 541 players per side. Both component identities hold within `1e-12` points per 100, and the largest absolute possession-weighted team-credit change was `2.31e-10` on offense and `7.32e-11` on defense, against a tolerance of `1e-6`. The replay, including booster training and all 42 folds, took 199.841 seconds and peaked at 1,673.906 MiB RSS on Apple Silicon. The [manifest](openrapm-held-back-manifest.json) pins the inputs, code and [calibration receipt](openrapm-held-back-receipt.json).

| Full-season extrapolation | Offense prior | Defense prior | Offense on-court | Defense on-court |
| --- | ---: | ---: | ---: | ---: |
| Between-team | 0.613 | 0.578 | 0.529 | 1.094 |
| Within-team | 0.872 | 0.692 | 1.323 | 1.191 |

These coefficients use the unadjusted box-prior ridge and one donor. The artifact `donor-components.parquet` contains the same-donor components through the prior-informed season ridge. The shrinkage estimates remain in the receipt.

## Scope and remaining work

The input clock is retrospective and the response uses raw stable-row points. Full game box counts retain the stable-row denominator proxy of the development adapter. The shipped adjusted free-throw and opponent-three targets, Box Adj role and shot-zone features, and dated hustle/body eligibility remain required for an exact reference. The #314 LEBRON attempt artifact provides an event-ownership bridge with game, stream, sequence, shooter and possession keys. In 2022–23 it exports 79,173 three-point and 32,481 regular free-throw attempts. The OpenRAPM bridge still needs technical free throws, period clock linkage for late threes, and its own source-specific expectation pools. [Attempt ownership](lebron-luck-adjustment.md)

The current single donor supports component verification. The issue calls for the completed multi-season donor panel and the eight-nearest or strictly historical selection rule before outer validation.

The strict 2023–26 evaluation remains gated on archived game and stream revisions with eligible receipts. No outer results or published OpenRAPM ratings enter this checkpoint. [Receipt availability](openrapm-development.md#historical-availability)

## Reproduce

Use BIL's local data, the clean pinned upstream checkout, and the locked OpenRAPM extra. The benchmark needs the OpenMP runtime on Apple Silicon.

```sh
OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 \
uv run --locked --extra pilot --extra rapm --extra openrapm \
  python -m bil.models.openrapm.development "$openrapm_checkout" \
  /tmp/openrapm-held-back --held-back
```
