# Live jobs on the Mac mini

How the `com.basketball-intelligence-lab.*` LaunchAgents are watched, isolated and archived (#931).
Installing, changing or removing a live job needs the maintainer's written approval.

## Watchdog

`scripts/ops_watchdog.py` checks three times a day (09:40, 17:40, 22:40) and when the user logs in:

| Check | Problem when |
|---|---|
| Each job in `~/Library/LaunchAgents` | not loaded, last exit not 0, its Python is missing, its error log grew, or no output since its last scheduled start (45 minutes' grace) |
| End dates (`--until`, `--end`) | passed, and the job is still loaded |
| The live season (`runs/*/nightly-*`) | no finished night today, under 97% of games accepted, or over 1% of player-games without matchups |
| The SSD | under 100 GB free |

It reads each job's schedule from its plist, so a new job needs no change here. It uses macOS's own
Python and only the standard library, so a broken environment cannot stop it. An alert is a macOS
notification when a new problem appears, then once a day while it lasts, and when all is well again.
`state/status.json` has the last result and `state/alerts.log` every alert.

One thing it cannot do is report its own absence. `status.json` older than a day means it did not run.

## Other operations jobs

- **`pit-archive`** (10:15, 22:15) copies each file the live runner downloaded into a store that
  never changes a file, before the runner removes it after 7 days. Upstream overwrites its season
  files, so earlier versions exist nowhere else. About 11 MB a day in December.
- **`capture-movement`** (hourly, minute 7) saves the NBA's transaction list, so that a transaction
  dated only by day also has the hour it first appeared. The request is conditional.

```sh
LIVE="/Volumes/Mini SSD/bil-live-865"
scripts/install_ops_launchd.sh ops-watchdog --live "$LIVE"                       # dry run
scripts/install_ops_launchd.sh pit-archive --live "$LIVE" --store ABSOLUTE_PATH
scripts/install_ops_launchd.sh capture-movement --store ABSOLUTE_PATH/data/raw/local-captures
```

Add `--install` after approval. To remove one: `launchctl bootout gui/$(id -u)/LABEL`, then delete
its plist from `~/Library/LaunchAgents`. Its folder under Application Support keeps its data.

## Environments

A job must not use the main checkout's `.venv`: a partial `uv sync` there stopped
`availability-170-daily` from 2026-12-16 to 12-20. `scripts/isolate_launchd_venv.sh JOB` plans a
separate environment with the same Python and the same locked packages (684 MB);
`--install` builds it and points the plist at it, and `--rollback` restores the earlier plist.
Still on the main `.venv` on 2026-12-24: `availability-170-daily`, `jalen-v3-shadow`,
`capture-postgame-live`, `capture-pregame-lineups` and `capture-pregame-rosters`.

## Sleep, restarts and logout

- On mains power the Mac mini never sleeps (`pmset -g custom`: `sleep 0`). Only the display does.
- After sleep, launchd starts a missed `StartCalendarInterval` job once, on waking. A missed
  `StartInterval` start is skipped. After a restart, missed starts are not made up.
- LaunchAgents run only while the user is logged in. After a power cut this Mac starts by itself
  (`autorestart 1`); whether it also logs in is the maintainer's choice in System Settings. The next watchdog run names any job that missed its time.

## Known, and not faults

- `season/data/snapshot.json` of a live night does not match the two box logs beside it.
  `bil.data.live_slate.add` appends stand-in rows for the day's unplayed games after the hashes are
  recorded. Build a season from a fresh conversion, never from that folder.
- `game-context` rows need a neutral-site flag. `season_extension.fill_crosswalk` supplies missing
  game matches for regular-season, playoff, play-in and NBA Cup games. A game that still has none
  stops the night on purpose.

## Superseded builds in `data/processed`

Inventory of 2026-12-24. The folder holds 22 GB, the SSD has 295 GB free, so nothing is urgent. These
have a later version. No code, test or live job reads them, and no committed record pins their hashes;
research notes mention them as history. They come to 4.2 GB.

| Build | MB | Later version |
|---|---:|---|
| `pipm-rating-v1` | 1,458 | `pipm-rating-v2` |
| `bpm-rating-v1`, `bpm-rating-v2` | 1,722 | `bpm-rating-v4` |
| `pulse-current-v1-rebuild` | 647 | a reproduction of `pulse-current-v1` |
| `xpm-stack-v1` | 97 | `xpm-stack-v5` |
| `xpm-rolling-v3` | 70 | `xpm-rolling-v4` |
| `xpm-possessions-v1` | 87 | `xpm-possessions-v3` |
| `lebron-rapm-v1` | 72 | `lebron-rapm-v3` |

The other older versions are still read by code or pinned by a committed record, including
`bpm-rating-v3`, `xpm-stack-v4` and `lebron-box-prior-v3` and `-v4-aligned`. They must stay.
