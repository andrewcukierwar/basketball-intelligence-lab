# Live jobs on the Mac mini

How the `com.basketball-intelligence-lab.*` LaunchAgents are watched, isolated and archived (#931).
Installing, changing or removing a live job needs the maintainer's written approval.

## Watchdog

`scripts/ops_watchdog.py` checks three times a day (09:40, 17:40, 22:40) and when the user logs in:

| Check | Problem when |
|---|---|
| Each job in `~/Library/LaunchAgents` | not loaded, last exit not 0, its Python is missing, its error log grew, or it was due (45 minutes' grace) and launchd's count of its starts has not moved |
| End dates (`--until`, `--end`) | passed, and the job is still loaded |
| The live season (`runs/*/nightly-*`) | no finished night yesterday (from noon: today), an unreadable record, under 97% of games accepted, or over 1% of player-games without matchups |
| The SSD | not there, or under 100 GB free |

It reads each job's schedule from its plist, so a new job needs no change here. It uses macOS's own
Python and only the standard library and is installed on the internal disk, so neither a broken
environment nor a missing SSD can stop it. An alert is a macOS
notification when a new problem appears, then once a day while it lasts, and when all is well again.
`state/status.json` has the last result and `state/alerts.log` every alert.

A missed start stays a problem until the job runs. It cannot report its own absence: `status.json`
older than a day means it did not run. It also cannot name a missed start of a job that has started
again since.

## Other operations jobs

- **`pit-archive`** (10:15, 22:15) copies the downloads of each night into a store that never changes
  a file, before the runner removes them (it keeps the last 7 days with a whole build). Upstream
  overwrites its season files, so earlier versions exist nowhere else. About 11 MB a day in December.
  It keeps the versions a night was built from. When upstream is not ready, the runner deletes that
  download within a minute, and it is not archived. Every run also checks that each
  listed night still has all its files unchanged, and restores one while the runner still has it.
- **`capture-movement`** (hourly, minute 7) saves the NBA's transaction list. A transaction dated only
  by day then also has the hour in which this job first saw it; a failed request widens that. The
  request is conditional. These copies are for research: the live runner still reads the list of the
  11:00 and 16:30 pregame captures.

- **`tipoff`** (every 5 minutes) reads the NBA's daily lineups file on stats.nba.com while a game tips within the hour,
  and forecasts a game again once both fives are confirmed. It also keeps the inactive players. See [m14-tipoff](research/m14-tipoff.md#the-job-932). It runs on `live-865`'s
  code, so it fails while that is being reinstalled.
- **`injury-quarters`** (minutes 20, 35, 50) saves the NBA's
  injury reports of :15, :30 and :45 from 9:15 to 22:45 Eastern, in its own store. The hourly job keeps
  those of the full hours and does not change. No model reads the store yet. The acceptance test of #932
  is seven game days with all 56 reports of both jobs a day (392). The audit exits with 1 when
  a report of the days it is given is missing, late or wrong; that there are seven is for the reader to see:

  ```sh
  JOB="$HOME/Library/Application Support/Basketball Intelligence Lab/availability-55"
  .venv/bin/python -I scripts/injury_quarters.py "$JOB/../injury-quarters/reports" --audit DAY1 DAY2 ... DAY7 \
    --hourly "$JOB/snapshots" --pypdf "$JOB/pdf-dependency"
  ```

```sh
LIVE="/Volumes/Mini SSD/bil-live-865"
scripts/install_ops_launchd.sh ops-watchdog --live "$LIVE"                       # dry run
scripts/install_ops_launchd.sh pit-archive --live "$LIVE" --store ABSOLUTE_PATH
scripts/install_ops_launchd.sh capture-movement --store ABSOLUTE_PATH/data/raw/local-captures
scripts/install_ops_launchd.sh tipoff --runner "$HOME/Library/Application Support/Basketball Intelligence Lab/live-865"
scripts/install_ops_launchd.sh injury-quarters --store "$HOME/Library/Application Support/Basketball Intelligence Lab/injury-quarters/reports"
```

A new job that runs on `/usr/bin/python3` may get "Operation not permitted" on the external disk: give it a store
on the internal one, or pass `--python ABS` to `install_ops_launchd.sh` pointing at an internal-disk standalone Python
(for example the uv-managed CPython binary used by `live-865`) that has macOS launchd access to the external volume. Add `--install` after approval. To remove one: `launchctl bootout gui/$(id -u)/LABEL`, then delete
its plist from `~/Library/LaunchAgents`. Its folder under Application Support keeps its data and
logs. To install it again, first move that folder's `runtime` and `venv` away.

## Environments

A job must not use the main checkout's `.venv`: a partial `uv sync` there stopped
`availability-170-daily` from 2026-12-16 to 12-20. `scripts/isolate_launchd_venv.sh JOB` plans a
separate environment (684 MB) with the job's Python version and every package of this checkout's
lock. `--install` builds it and points the plist at it. It refuses while the job is running, and puts
the earlier plist back if launchd does not take the new one. `--rollback` does so later.
Still on the main `.venv` on 2026-12-24: `availability-170-daily`, `jalen-v3-shadow`,
`capture-postgame-live`, `capture-pregame-lineups` and `capture-pregame-rosters`.

## Sleep, restarts and logout

- On mains power the Mac mini never sleeps (`pmset -g custom`: `sleep 0`). Only the display does.
- After sleep, launchd starts a missed `StartCalendarInterval` job once, on waking. A missed
  `StartInterval` start is skipped. After a restart, missed starts are not made up.
- LaunchAgents run only while the user is logged in. After a power cut this Mac starts by itself
  (`autorestart 1`); whether it also logs in is the maintainer's choice in System Settings. A restart also resets launchd's counts, so the watchdog
  can miss a start that fell in the time the Mac was off.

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
