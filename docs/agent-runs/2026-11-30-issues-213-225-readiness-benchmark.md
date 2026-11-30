# Agent run: EPM fidelity gap audit (#213) and permitted EPM benchmark inventory (#225)

- **Date:** 2026-11-30
- **Status:** Ready for independent review and PR
- **Related issues:** #213, #225, #212, #226, #227, #228, #40, #42, #129, #148, #169, #215, #223, #253, ADR-0001, ADR-0049
- **Branch:** `antigravity/issues-213-225-readiness-benchmark`

## Objective and authorized scope

Deliver the two P0 governance/framing deliverables for R1++ (`#212`):
1. **`#213`:** Source-linked Documented/Inferred/Experimental EPM fidelity gap matrix ranked by impact/feasibility, consolidated R1/R1++ result & negative-experiment index, strict ADR-0001 frozen-candidate separation, and maintainer-approved R1++ readiness gate (`G1`–`G6`).
2. **`#225`:** Strictly metadata/rights-only audit of the 2026-11-26 Dunks & Threes permission record and all 10 local `data/raw/epm-wayback/` files (zero unpinned EPM values opened), honest disclosure of unavailable head-to-head game-forecast components, and matched benchmark contract for `#227`.

## Work completed

- **`docs/research/epm-fidelity-audit-and-readiness.md` (`#213`):**
  - Audited BIL's frozen `EI v1` incumbent and every completed/active R1++ trial against `docs/research/epm-methodology.md` and `docs/research/epm-uncertainties.md` in a 10-row ranked gap matrix.
  - Defined the 3-tier evaluation cohort hierarchy (Tier A exposed 2023–25 dev, Tier B 2025–26 modern backfill, Tier C 2026–27+ prospective pre-tip paper forecasts), matched baselines (`hca`, `team_daily`, `EI v1`, separate oracle-minutes diagnostic), and paired clustered bootstrap intervals (game, Monday-start week, player).
  - Recorded the maintainer-approved 6-gate R1++ readiness rubric (`G1`–`G5` mandatory independent gates + `G6` strictly non-gating post-freeze EPM diagnostic) and the strict one-way `#226 → #227 → #228` frozen-candidate barrier.
  - Consolidated all positive, inconclusive, and negative experiments (`#5`–`#259`, `EXP-0001`–`EXP-0027`) and remaining blockers.
- **`docs/research/epm-benchmark-inventory.md` (`#225`):**
  - Audited `docs/data-sources.md` line 37 (2026-11-26 permission record) and inventoried all 10 files in `data/raw/epm-wayback/` via `ls` and `shasum -a 256` plus existing logged metadata only (**zero unpinned EPM values read**).
  - Documented the variant split (`Season EPM` 2021–24 vs. `Expected EPM` 2024–26) and date-alignment lags, and honestly marked historical/prospective pre-tip EPM game-forecast head-to-head and live/API scraping as **`UNAVAILABLE`** unless separate written permission and verified pre-tip timestamps are established.
  - Registered the like-for-like archived public `/epm` player-rating benchmark contract (§4.1–§4.2) and conditional game-forecast contract (§4.3) for `#227`.
- **`README.md`:** Linked both documents in the top-level Documentation index.

## Verification

- Metadata-only inventory verified via `shasum -a 256 data/raw/epm-wayback/*.html` and cross-checked against `docs/research/epm-agreement-protocol.md`, `docs/research/r1-holdout-pins.json`, and `docs/research/r1-holdout-access-log.md`.
- Zero unpinned EPM HTML files parsed; zero network requests made.
- Fresh-context independent review and CI checks run prior to merge.

## Next actions

1. Complete active R1++ modeling ablations (`#221`/`#249–#250` defensive tracking shrinkage, `#218` centering/cold-start, `#222` age/era, `#224`/`#239` skill context).
2. Assemble and freeze the `#226` improved EPM candidate strictly on independent outcomes before running `#227` external EPM diagnostics and `#228` go/no-go audit.
