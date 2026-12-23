# Nightly runner for 2026-27: timing and parity (#865)

**Evidence class:** Inferred (engineering checks on finished games). No live, prospective or betting claim.
**Status:** built and tested by hand on the Mac mini. Not installed; that needs the maintainer's approval.

The runner updates `joint_context` margins and `full` totals (ADR-0101) every day, with `joint` and `v10` as shadows,
and feeds them to the player lines, the simulator, the ratings and the export files.
How to run and repair it: [refresh.md](../refresh.md#nightly-runner-for-2026-27-865). Files it writes: [live-exports.md](../live-exports.md).

## How it reuses the tested models

- **Same code.** Minutes, v10 and totals call #864's stages unchanged. Each pass first rebuilds 2021-22 to 2025-26 and stops if any sealed forecast is missed.
- **Today's games.** The frozen builders expect finished games. Today's games enter with copied box scores as placeholders, and the check below shows that they do not matter.
- **Injury reports.** They come from the #55 store in the format the models were tested on. On December 12, 19 and 21, every player and status matched the later published dataset; only long reason texts differed.
- **Ratings.** BIL-Joint's filter only moves forward in time, so a night continues from the state the last night saved. Any changed input sends it back to the start of the season, or to the beginning.

## Time and memory

Mac mini, 10 cores, 16 GB. Stored downloads were used, except where noted. At most three steps run together.
"Together" adds up every process every three seconds, and counts shared pages more than once.

| Run | Minutes | Largest step | Together |
| --- | ---: | ---: | ---: |
| First night, from nothing (December 20) | 25.2 | 5.1 GB | 5.2 GB |
| Next night, continued (December 21) | 8.4 | 4.7 GB | 4.6 GB |
| Refresh with new injury reports, 18:10 | 5.9 | 4.2 GB | 4.1 GB |
| Refresh with the day's last reports | 5.8 | 5.3 GB | 4.8 GB |
| Night with its own download (December 22) | 8.7 | 4.4 GB | 4.7 GB |

A short peak inside one step can fall between two samples, so the largest step can exceed the sampled total.
Before the filter could continue, the rating step alone took 20 to 30 minutes every night. It now takes about 3.

## Parity

| Check | Result |
| --- | --- |
| Live forecasts against #864's batch build: all 433 games to December 21, `joint`, `joint_context`, v10 and both totals | None changed. Largest gap 6e-14 |
| Minutes, same games | Gap 0 |
| Continued ratings against a full build: 1,055,990 player-days | Largest gap 1.5e-14 points per 100. Standard errors equal |
| December 21 with other games' box scores as placeholders: every forecast, stat line and simulated draw | None changed. Largest gap 6e-14 |
| Replay of the December 21 night: every export file | identical, with the rating filter started from nothing |
| `lines` against #845, all eight stats; `environment` against #791, 6,140 games | Equal up to the saved files' rounding |

`tests/test_live_runner.py` and `tests/test_live_resume.py` hold the same rules on small made-up seasons:
a refresh equals a batch build on the new minutes, and a continued filter equals the whole one across a debut, a trade, a new season and a corrected game.

## Failures tried

| Situation | What happened |
| --- | --- |
| Day without games | Finished in 2 seconds, nothing published |
| Yesterday's games missing, 11:00 New York time | Waited quietly |
| Same, 15:00 | Alert naming the games, exit code 1, nothing published |
| Refresh without a night's build | Alert, exit code 1 |
| Second run while one is going | Refused by the lock |

## Differences from the past-season tests

- **Heads on the chosen model.** #791 and #792 were tested with v10's margins. With `joint_context` margins the player lines' error (CRPS) fell 0.0025% and the margin distribution's went from 7.667 to 7.637, so nothing got worse.
- **Report timing.** The store keeps one report an hour, so a 7:00 game uses the 6:00 report, not the 6:30 one.
- **Missing possessions.** 60 of the first 434 games have none (#861). Ratings learn nothing from those games beyond their box scores.
- **Early games.** The sources update between 7:30 and 13:50, so a noon game can start before its forecast exists.

## Limits

- One download from the live sources was tested, not a run of days. The first weeks after installing should be watched.
- Hourly refreshes were run by hand, not by the scheduler.
- Outside timestamps (`witness`) are tested with a stand-in service only and are off by default.
