# Agent run: a check of which NBA addresses answer

- **Date:** 2026-12-25
- **Status:** Awaiting review, then a run by the maintainer
- **Related issues:** #944, #945, #946, #673, #674, tracker #947
- **Branch:** `claude/issue-944-diagnostic`

## Objective and authorized scope

Write the diagnostic that #944 asks for. **It has not been run, and no NBA host was contacted.**

## Work completed

- `bil.data.nba_paths_944` and its tests, and a section in `docs/refresh.md`.

## Key decisions and discoveries

- It uses the system's curl, which speaks HTTP/2, so nothing has to be installed.
- It refuses to run without the maintainer's flag, or when the default route is a VPN interface. A VPN that leaves the default route alone is not noticed.
- It sends the browser-origin headers that `local_capture` already uses, reads robots.txt first and never retries.

## Verification performed

| Check | Actual result |
| --- | --- |
| Focused tests, with a local server for curl | 14 passed |
| Requests to NBA hosts | Not run |

## Next actions

- Maintainer: run the command in `docs/refresh.md`. The table decides whether a capture client is worth building.
