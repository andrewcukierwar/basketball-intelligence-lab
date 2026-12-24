# Agent run: separate shown scales for offense and defense

- **Date:** 2026-12-24
- **Status:** Built and tested, and on the local site. The nightly runner still has the older code.
- **Related issues:** #921, #909
- **Branch:** `claude/issue-921-side-scales`

## Work completed

- The site shows offense × 0.93 and defense × 0.85 (`bil.site.scale`); impact, ranges, WAR, parts, four factors, team pages, benchmarks and past seasons follow. Rule and evidence: ADR-0121 and [results](../research/side-scales-921.md).
- `bil.evaluation.side_scales` measures the scales. Trades and rest are now worked out in the model's own points.
- The library of past seasons holds both sides. Site data schema is 1.13.

## Verification performed

| Check | Actual result |
| --- | --- |
| Local rebuild from the December 23 night against the edition before | Games, props, fantasy and season files identical; 60 sample trades within 0.01 (rounding); offense + defense = impact within 0.01 for all players |
| Package tests, web server tests, 89 page tests, `ruff`, `mypy` | Pass |

## Remaining

- The runner writes site data with its pinned older code (schema 1.12), which the updated server refuses. Update the runner (`docs/refresh.md`) before its next build.
- The pair is slightly worse than one scale on this season's 353 games so far (2.98 against 2.92). Look again at the end of the season.
