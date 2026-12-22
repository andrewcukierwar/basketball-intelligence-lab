# Agent run: prospective protocol and window spec

- **Date:** 2026-12-22
- **Status:** Awaiting maintainer approval
- **Related issues:** #783 (follows #833; separate from #668, #680, #704, #544 and #44)
- **Branch / commit / PR:** `claude/issue-783-protocol`. **Do not merge without the maintainer's approval.**

## Objective and authorized scope

The maintainer asked for the protocol and test window before the December 31 freeze, including witnessed opening-line logging paired with a
sealed early forecast, isolated from the T−30 cohort. No live changes.

## Work completed

- `docs/research/m12-pure-prospective-plan.md` is now the protocol for both cohorts, with a window spec and what approval covers.
- `m12_early_power.py` and tests compute the early cohort's sample sizes.

## Key decisions and discoveries

- **#833's "300 games" was wrong.** Confirming its margin gain would take about 6,900 games. The report is corrected.
- The early test therefore uses line movement toward the forecast. In stored data that is positive in all seven seasons with opening lines, but it was
  found after the fact and those lines have no times.
- The paired line must arrive after the forecast's outside timestamp, so the forecast never gets a head start.

## Verification performed

| Check | Actual result |
| --- | --- |
| Full tests, ruff, mypy | Pass |
| Review by GPT-6.3 Astra (medium) | Six gaps: line freshness, pairing deadlines, schedule changes, early access to results, the exact statistic, and overstated power. All rewritten. A focused re-review cleared four and asked for two wording fixes, on late cancellations and on what the power figures assume; both made, not reviewed again |

## Next actions

If approved: build the logger and live producers as their own proposals. Nothing starts from this merge.
