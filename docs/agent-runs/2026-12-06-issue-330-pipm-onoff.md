# Agent run: PIPM player-level luck-adjusted On/Off and AVG (M10b.2)

- **Date:** 2026-12-06
- **Status:** Completed after independent review, pending merge
- **Related issues:** #330 (parent #328), which unblocks #331
- **Branch / commit / PR:** `claude/issue-330-pipm-onoff`

## Objective and authorized scope

Implement spec §3.1, §3.2, §3.5 step 1, §3.8 and §4 ([pipm-methodology.md](../research/pipm-methodology.md)) on 19 canonical seasons, on descriptive, split-half and strict daily as-of clocks. Constraints:
- reuse #314's attempts
- edit nothing under `src/bil/models/lebron/`
- stay clear of Codex's `src/bil/evaluation/`

## Work completed

- `src/bil/models/pipm/onoff.py`: one DuckDB pass per season.
  - It builds daily per-stint counts from the canonical model rows and `lebron-luck-v4` attempts, then cumulative states at each cutoff (`gdate < cutoff`).
  - S6's arithmetic is in SQL.
  - Outputs: stint and player rows with adjusted, `raw` and shrunk columns.
  - Build: `data/processed/pipm-onoff-v1/`, 12 s and 0.46 GB for all seasons.
- `tests/test_pipm_onoff.py`: 11 tests.
  - the S6 fixture, exact and from raw inputs
  - teammate exclusion, mutation-checked
  - AVG signs and the zero rules
  - lineup accounting, traded players, zero leakage, padded-rate values and shrunk columns
- `docs/research/pipm-onoff.md` and `pipm-onoff-v1.json`: the method, checks and stability results.

## Key decisions and discoveries

- **Falsification check passed.** Luck-adjusted components beat raw on split-half and year-to-year stability in all 10 comparisons (development seasons only). The largest gains are on defense: year-to-year D-On/Off r is 0.291 against 0.229.
- **Season-clock defensive adjustments sum to exactly 0** league-wide, because each team's own opponent rate is used.
- **8 stints (all 19 seasons, at most 36.5 minutes) have box minutes but no canonical possessions.** #331 must give them zero components.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | 1196 passed, 15 skipped |
| `uv run ruff check .`, `ruff format --check .`, `mypy src` | Pass |
| Mutation check: exclusion removed on court, or in the pool | Tests fail as intended |
| Full build, lineup accounting | Error 0 in all 19 seasons |
| Independent review (fresh Opus Explore, high effort) | Round 1: 3 blockers (fixture tolerance, untested exclusion, shrinkage columns). Round 2: all resolved, no new blockers; one doc count fixed after. |

## Blockers and remaining risks

- The stability results are point estimates without intervals.
- The output SHA-256s are not bit-reproducible, because floating-point summation order varies. The values reproduce to 1e-9 (per the reviewer's in-memory recomputation of 2016–17).

## Next actions

#331: box prior, combination, second regression, team adjustment (`T-raw`, `T-sos`, `T-luck`, `T-off`, `T-pad`), carry, Wins Added and `pipm-refit`, all read from `pipm-onoff-v1`.
