# Market-Aware data contract and Hybrid proposal (#784, #789)

- **Issues:** #784, #789; parent #765. **Branch:** `claude/issue-784-market-contract`
- **Outcome:** proposal and synthetic-only code. Nothing real is approved, imported or scored.

## Done

- [Contract](../research/m12-market-aware-contract.md) with five options. It recommends one source, the Odds API
  consensus closing spread, because no other stored source has quote times.
- ADR-0093, marked Proposed. ADR-0084 stays in force.
- `bil.market_aware.contract`: eligibility, sealed Pure snapshots, join, cache key and labelled output. The approved
  source list is empty.
- Leakage tests on made-up games, and a guard that no other module reaches the package.

- [Hybrid proposal](../research/m12-hybrid-proposal.md) for #789. Documentation only; it recommends waiting.

## Independent review

Astra 6.3, medium effort, read-only, on #784. Fixed, with tests: callers could widen the approved list; wall-clock
comparisons failed when clocks change; the join trusted its keys; market output could be resealed as Pure; the cache
key ignored past results; missing games were not counted. Documented as a limit: a retrospective file cannot show
whether the publisher corrected an old line before it was downloaded. No second review was run.

## What touched real data

One count query on the #671 build: games per season and source with a closing spread, and how many had a quote time.
No line value was read.

## Next

- Maintainer: choose option A–E. #785–#788 stay blocked until then.
