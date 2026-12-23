# Agent run: forecast pages and the what-if tool

- **Date:** 2026-12-23
- **Status:** Completed; the PR records CI and review
- **Related issues:** #798 (tracker #763), builds on #797
- **Branch / commit / PR:** `claude/issue-798-forecasts-whatif`

## Objective and authorized scope

Pregame margins, chances, totals and ranges with their cutoff and freshness, and a tool that redoes the forecast when a player sits or plays limited
minutes. No market data. Part of the maintainer's request for #797 to #804 on the local site.

## Work completed

- `bil.live.whatif` asks the real minutes code what each status would do and saves the night's coefficients; `bil.site.scenario` repeats the arithmetic.
- The pages `/forecasts` and `/forecasts/<game>`, and the API behind them. Synthetic data moved to `web/invented.py`.
- `bil.evaluation.m13_whatif_parity` compares the tool with full rebuilds. [Results](../research/m13-whatif.md), ADR-0105 and the site guide.

## Key decisions and discoveries

- The tool repeats the model exactly instead of approximating it, so its answer never disagrees with the published forecast.
- Independent review found four blockers: a check that could not fail, missing returning players, loose limits that raised minutes, and a totals choice the
  tool does not know. All were fixed and the comparison was rerun.

## Verification performed

| Check | Actual result |
| --- | --- |
| Comparison with full rebuilds, 18 changed games | Equal to rounding error |
| `shared.pkl` with and without the extra questions | Byte-identical |
| Pages on real December 22 data at 390 and 1280 pixels | Viewed |
| `tests/test_scenario.py`, `tests/test_site.py`, API tests, Playwright, Ruff, strict mypy | Pass |
| Full pytest suite | CI only |

## Blockers and remaining risks

- Minute limits are untested by data. The `shared` step takes about two minutes longer.

## Next actions

#799 adds the fantasy page.
