# Agent run: build the #783 betting-line logger

- **Date:** 2026-12-22
- **Status:** Awaiting maintainer approval to install
- **Related issues:** #856, #783
- **Branch / commit / PR:** `claude/issue-856-line-logger`

## Objective and authorized scope

The maintainer approved building the logger and opening its PR, with tests and review. Live installation, burn-ins and the December 31 freeze are held for
separate approval at each step.

## Work completed

- `src/bil/data/line_logger.py`: polling, permanent storage, the plan's line rules, and a counts-only status command.
- A launchd template and `scripts/install_line_logger_783_launchd.sh`, which only renders a file unless given `--install`.
- Rule, storage, installer and import-guard tests. [Runbook](../research/m12-line-logger.md).

## Key decisions and discoveries

- The logger is one standard-library file so the job can run a frozen copy that cannot reach forecasting code or its data.
- Polling saves raw replies and never reads a line, which keeps the "no early look" rule simple.
- The closing line is the last valid one within 15 minutes of tip. The plan's wording also allows a stricter reading, where only the very last poll counts.
- Field names were checked against stored #489 captures by shape and agreement only. No line value was printed.

## Verification performed

| Check | Actual result |
| --- | --- |
| Logger tests, including a full install with a stand-in `launchctl` | See the PR |
| Full tests, ruff and strict mypy | See the PR |
| Live request to ESPN | Not run (ADR-0051: the maintainer runs collectors) |
| Live install | Not run (held) |

## Blockers and remaining risks

Whether ESPN accepts the plain user agent, and how often pairs exist, are unknown until the rehearsal.

## Next actions

Maintainer: decide whether to install, and the dates. The plan allows line logging to rehearse from February 2027.
