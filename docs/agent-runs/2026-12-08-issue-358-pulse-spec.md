# Agent run: PULSE methodology specification (M11b.1)

- **Date:** 2026-12-08
- **Status:** Awaiting review
- **Related issues:** #358 (parent #357)
- **Branch / commit / PR:** `claude/issue-358-pulse-spec`

## Objective and authorized scope

Write the source-linked PULSE specification, covering:
- the 16-GB Kalman covariance design;
- the optional-dependency policy;
- the unknowns register;
- an ADR on not using published PULSE values;
- the preregistered #361 evaluation.

The maintainer authorized autonomous M11b work on 2026-12-06. On 2026-12-08 the maintainer asked to limit subagent use, so the lead wrote the spec directly.

## Work completed

- `docs/research/pulse-methodology.md`: the sources C0 to C2 with hashes; estimands; the §3 pipeline (stint panel, long-run target, cross-fitted four-model prior, REML ridge, rolling prior, stint-level Kalman); the pinned covariance design; dependencies; data periods; the unknowns register and exit gate; the published-values policy; and the §7 preregistration.
- `docs/DECISIONS.md`: ADR-0057.
- **Sources.** The following were read once each on 2026-12-08 and staged privately in `/tmp/pulse-sources/` (not committed):
  - `courtsignal.net/data/research-page.md` (the research page's Markdown);
  - `/data/catalog.json`;
  - `robots.txt`;
  - `sitemap.xml`.

  No rating or data files were read.

## Key decisions and discoveries

- **The two sources disagree.** The catalog's `methods` block describes an older ridge-only prior. The research page describes the four-model stack. The research page governs.
- **Sizing** (measured on canonical rows):

  | Quantity | Value |
  | --- | --- |
  | Players per season | 441 to 606 |
  | Distinct players | 2,259 |
  | Stints | 623,610 (520,310 before 2023-24) |

  A dense full-history covariance fits in memory (163 MB) but would take about 1 to 1.7 hours per filter pass, so it is rejected. The pinned design is an active-cohort block over a 400-day cohort (Original). It has a diagonal ablation, a preregistered runtime fallback, and a synthetic-recovery test that must pass first.
- **Fouls drawn** (catalog input) are not in BIL box logs. They are omitted. The lineup-regression features are omitted too, because they would need a shot-quality model.
- **The 2023 parent is frozen for evaluation seasons.** This departs from CourtSignal's season-by-season refit and follows the data-period rule.
- `uv` resolves `catboost==1.2.10` and `xgboost==3.4.1` on the local Python 3.14.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | See PR |
| `uv run ruff check .` / `ruff format --check .` | See PR |
| `uv run mypy src` | See PR |
| Independent review | See PR |

## Blockers and remaining risks

- The Kalman runtime estimates are arithmetic, not measured. #360 must measure them, and the fallback is preregistered.
- Whether canonical rows can isolate technical free throws is Unknown.

## Next actions

1. #359: add the `pulse` extra, then build Season PULSE.
2. #360: synthetic recovery first, then build Current PULSE.
3. #361: freeze, then score.
