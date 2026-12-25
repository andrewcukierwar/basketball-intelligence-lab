# Agent run: a live play-by-play feed and per-game WPA

- **Date:** 2026-12-24
- **Status:** Awaiting review
- **Related issues:** #940, #803, #796, #865, tracker #947
- **Branch:** `claude/issue-940-live-feed`

## Objective and authorized scope

Write and test, offline, a collector that feeds `bil.live.watch`, and export win probability added per game for 2026-27. No NBA or ESPN host was
contacted, nothing was installed and the live runner's version was not changed.

## Work completed

- `bil.data.live_pbp` collects ESPN's plays in the league's format and updates the forecasts. One command does everything.
- `bil.evaluation.live_feed_940` compares ESPN's plays with the league's files.
- The nightly export has a `game_credit` table.

## Key decisions and discoveries

- ADR-0130. The league's live host answered 403 to the installed capture job, while ESPN answers every time.
- The nightly run already computed per-game WPA for the website. `docs/live-exports.md` said that 2026-27 was not covered, which was out of date.

## Verification performed

| Check | Actual result |
| --- | --- |
| Final score, 120 games of 2025-26 | Same in 118. ESPN lacks the last basket in two |
| Every 30 seconds of play | Margin 99.5%, ball 99.9%, team fouls 100% equal |
| Files as they grew, 60 games | 0 of 8,399 refused |
| `game_credit` on the build of December 23 | 8,274 rows, 376 of 436 games |

## Blockers and remaining risks

- No real game has been followed. Delay, corrections and live calibration are unknown until the maintainer runs the command on a game night.
- 60 games of 2026-27 have no accepted possessions yet. #933's recovery raises that once the live runner uses it.

## Next actions

- Maintainer: run the command during games, then `python -m bil.live.watch --live DIR --score`.
- Maintainer: approve the live runner's new version, which starts the export.
