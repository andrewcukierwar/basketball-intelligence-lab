# Agent run: offline price checks

- **Date:** 2026-12-23
- **Status:** Partial. The offline parts are done; the rest waits for the maintainer
- **Related issues:** #804 (tracker #763), uses #671, #785, #800 and #868
- **Branch / commit / PR:** `claude/issue-804-market-eval`

## Objective and authorized scope

The evaluation-only parts of #804 that its gates allow, as part of the maintainer's request for #797 to #804. No purchase, no new data source, no market input to any model, nothing on the site.

## Work completed

- `bil.evaluation.m13_execution`: player-prop benchmark, spread movement from open to close, and stake sizes for bets that depend on each other. ADR-0111, [results](../research/m13-execution.md).

## Key decisions and discoveries

- Closing lines lie almost halfway from the opening line to the forecast. The forecast can use later injury reports, which may explain much of it; this was not measured. Opening and closing lines mostly come from different sources.
- At the close, betting every game returned nothing. Larger gaps did better, but that is one of several looks at exposed seasons.
- The first review found 17 closing lines seen outside the forecast-to-tip window, a push mistake in the player-prop benchmark, and claims beyond the evidence. All were fixed; the returns hardly changed.
- Stored opening lines have no time of day, so moves before and after injury news cannot be separated.

## Verification performed

| Check | Actual result |
| --- | --- |
| Study on 5,406 games | See the results document |
| `tests/test_execution.py`, market isolation tests, Ruff, strict mypy | Pass |
| Player-prop benchmark on real prices | Not run: no approved source |
| Full pytest suite | CI only |

## Blockers and remaining risks

- No licensed source of timed player-prop prices. No prospective evidence yet.

## Next actions

Maintainer: decide on a source of player-prop prices, or leave #804 closed to further work.
