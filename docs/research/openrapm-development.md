# OpenRAPM development checkpoint

This run delivers the [M10d methodology](openrapm-methodology.md), an availability audit of the pinned archive, a pre-2023 retrospective box-prior build, and direct synthetic parity on the pinned source. The strict historical benchmark remains gated on eligible source revisions.

The following receipt audit records archive capture timing. The maintainer subsequently authorized historical played-date replay on the same pins for the M10d benchmark. [Played-date contract](openrapm-methodology.md#clock-contracts)

## Historical availability

The audit joined each admitted model row to its exact game revision. It required both the model stream and game receipt, then tested their later timestamp against the evaluation boundary in NBA Eastern time. It read identifiers and availability metadata only. The earlier registered archives are counted before the later control-conflict exclusions, so these counts are upper bounds. [Machine-readable receipt](openrapm-coverage.json)

| Period | Pinned model rows | Eligible before July 1, 2026 |
| --- | ---: | ---: |
| Pre-2023 development, 16 pinned seasons | 3,368,831 | 0 |
| 2023–25 Gold | 445,204 | 0 |
| 2025–26 Silver | 223,996 | 0 |
| Total | 4,038,031 | 0 |

The first effective game/stream receipts across these rows are from November 23, 2026. Silver is from November 28. Therefore any strict 2023–26 fit on these versions would have no eligible parents, including at the end of the requested evaluation period. Earlier verified revisions are required to recover the original strict historical estimand. A separately registered chronological retrospective study is feasible under the [BIL validation contract](../validation-strategy.md), with archive dates and inputs explicitly labeled.

## Pre-2023 descriptive adapter

The prototype maps stable possession rows and their matched box logs into the pinned upstream design, padding, feature and LightGBM routines. It trains on 2018–19 through 2021–22, excluding 2022–23 from both label and booster parents. It builds full and day-rounded partial training windows, uses the source's defensive label unshrink, and checks every bootstrap's held-out player partition. The development arm uses raw scoring and initial-possession context. Full game box counts use stable-row exposure as a denominator proxy. Across the five pilot seasons these rows cover 1,066,152 of 1,237,323 possessions (86.17%). Reconcile exposure within each player-game before making a box-rate fidelity claim. Opening lineup is a starter proxy. Body values and median imputation use complete season roster archives, including for partial training windows. These snapshots are capture-bound. All hustle columns are missing in this pilot, including partial-season inputs for which only totals are archived. This arm exercises feature and fitting plumbing without making a full-reference or predictive-performance claim.

The measured build produced 541 finite O and D priors in separate player-season Parquet files. It used 771 training players and 10,671 training rows per side. An earlier two-season pilot had too few rows for the pinned defensive leaf minimum. The four-season fit produced feature splits in all 60 offensive and 60 defensive boosters without changing that setting. It took 43.7 seconds and 1.34 GiB peak RSS on Apple Silicon, with one LightGBM thread. The receipt records source pins, player counts, missing feature counts, and output digests. [Development receipt](openrapm-development-receipt.json)

The native team-total projection matched the upstream result within `8.89e-16` per player on a traded-player fixture. Exposure-weighted team totals reconciled within `9.10e-13`. The independent season-ridge solver matched pinned OpenRAPM on standard, shifted-prior and aliased-context weighted synthetic designs with both fitted and held scales. The largest rating difference was `9.44e-10` and the largest fitted response difference was `4.65e-11` points per 100. These checks cover two numerical components. The real held-stint Box Adj line, the two shrinkage layers, final reference tables and outer forecasts remain work for #342–#344.

## Reproduce

Use the pinned upstream checkout and BIL's local data roots. On Apple Silicon, LightGBM needs a compatible OpenMP runtime. The measured run used Homebrew's libomp 23.1.7 from an extracted temporary bottle, with `DYLD_LIBRARY_PATH` set to the extracted library directory. The optional extra leaves LightGBM outside the default test environment.

```sh
uv run --locked --extra pilot --extra rapm \
  python -m bil.models.openrapm.coverage --output /tmp/openrapm-coverage.json

uv run --locked --extra pilot --extra rapm --extra openrapm \
  python -m bil.models.openrapm.development "$openrapm_checkout" /tmp/openrapm-development

uv run --locked --extra pilot --extra rapm --extra openrapm \
  python scripts/benchmark_openrapm_prior.py "$openrapm_checkout"
```

The [held-back development donor](openrapm-held-back-development.md) extends this adapter with the fitted prior-context line and post-fit shrinkage calibration.
