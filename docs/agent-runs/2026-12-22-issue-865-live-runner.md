# Agent run: nightly live runner for 2026-27

- **Date:** 2026-12-22
- **Status:** Complete
- **Related issues:** #865 (follows #861 and #864, feeds #797 and #798)
- **Branch:** `claude/issue-865-live-infrastructure`

## Objective and authorized scope

Run #864's choice every day with all downstream heads, guards, exports and a runbook. No live install without the maintainer's approval.

## Work completed

- `src/bil/data/live_slate.py`, `live_reports.py`: today's games and the #55 injury reports in the season folder's format.
- `src/bil/live/`: steps, runner, export, heads, the split of BIL-Joint, and its continued filter (`resume.py`).
- `tests/test_live_runner.py`, `tests/test_live_resume.py`; a launchd template and an installer that only renders by default.
- [Report](../research/m12-live-runner.md), [runbook](../refresh.md#nightly-runner-for-2026-27-865), [export fields](../live-exports.md), ADR-0102.

## Key decisions and discoveries

- **Continue, do not refit.** The joint filter took about 30 minutes a night from 2014 on. It now continues from the last night, the step takes 3 minutes, and the ratings are the same.
- **Fixed on the way.** Without a rating table for the day, the loader silently used the previous day's. `rating_panel` now writes one, and a test covers it.
- A nightly build that breaks three times stops retrying, so a real fault does not use the machine all day.

## Verification performed

| Check | Actual result |
| --- | --- |
| Timed runs, parity, replay, failure cases | See the [report](../research/m12-live-runner.md) |
| Full test suite, ruff, format, strict mypy | Pass in CI on `8759c0de`; the last local full run was before the final fixes |
| Installer | Rendering checked; `--install` not run |
| Independent review | Astra 6.3, medium effort: code approved at `8759c0de`, then the evidence. All findings fixed |

## Blockers and remaining risks

- Only one real download was exercised, and never through launchd.
- Private outputs are in `/Volumes/Mini SSD/bil-865-out`; the runs used for the report are in `live5`.

## Next actions

- Maintainer: decide on the install, and whether exports get outside timestamps.
- #797 and #798 can build on the export files now.
