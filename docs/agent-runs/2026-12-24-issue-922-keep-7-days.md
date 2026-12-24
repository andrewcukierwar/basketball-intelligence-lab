# Agent run: keep 7 days of nightly runs, and run everything from main

- **Date:** 2026-12-24
- **Related issues:** #922
- **Branch:** `claude/issue-922-keep-7-days`. Decision: ADR-0120.

## Objective and authorized scope

The maintainer asked for the old worktrees to go, for everything to run from main, for 7 days of live runs instead of 14, and for the shadow job to skip days without games.

## Work completed

- `bil.live.prune` keeps 7 days with a whole build. The low-disk setting was also 7, so it is gone.
- On the maintainer's Mac, outside this repository: 99 worktrees removed from the SSD (no branch deleted), the main checkout fast-forwarded, and one local site served from it on port 5173.
- The live runner was reinstalled at `2f1730a3`, because the site needs data schema 1.12.
- The private JALEN v3 shadow job runs from its own pinned worktree in `Application Support`. Its forecast step gave identical files from the old and the new place. It now ends quietly on a day without games.

## Key decisions and discoveries

- A full game day takes about 11 GB, not the 7 GB that ADR-0115 assumed.
- The shadow job needs a git checkout, because its code calls `git rev-parse HEAD:src`.
- Lab scripts that name a night's `season` folder stop working once that night is pruned. Give them a newer night.

## Next actions

Reinstall the live runner at the merged commit, so that it uses the new retention.
