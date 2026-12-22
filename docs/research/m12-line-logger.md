# Betting-line logger for the early cohort (#856)

**Status: built, not installed.** Installing it, the 14-day rehearsal, the burn-in and the freeze each need the maintainer's written approval.
The rules come from the approved [prospective plan](m12-pure-prospective-plan.md) (#783). Evidence class: **Original** tooling. No line has been collected.

## What it does

- Every 10 minutes it saves ESPN's scoreboard for today and the next two Eastern dates: at most three requests to one host. There are no retries or
  redirects; the next poll is the retry.
- Each request is on record before it is sent, and its outcome is a second read-only file: received time, status, the server's date and cache headers,
  and the hash of the raw reply. The reply is saved compressed under that hash. A broken reply keeps whatever arrived and is never used for a line.
- Polling never reads a line. The book is chosen only when the log is read, and its exact name is fixed in the freeze.
- It runs from a frozen copy of one file, `src/bil/data/line_logger.py`, in its own folder and its own Python environment. It imports nothing from
  the rest of the project, and tests stop the rest of the project from importing it or naming its store.
- It stops sending requests after its end date.

At about 17 KB per compressed scoreboard, expect up to 8 MB a day, or about 1.3 GB for a season.

## How the rules were read

| Case | What the code does |
| --- | --- |
| Closing line | The last reply received before tip decides. If it has no valid line, or is over 15 minutes old, there is no closing line. A request that got no reply at all is passed over. |
| Opening line | The poll before must be on time, list the game without a line and be at most 15 minutes older. Otherwise the first line is logged but not called the opening line. |
| Game disappears from the scoreboard | It still counts, as a miss, and its ID is listed. Only a game that ESPN marks postponed or cancelled, or lists on another date, leaves. Check each against the league's notice. |
| Market listed as "OFF" | Not a line, and not proof that no line had been posted. |
| ESPN's own spread fields disagree | Unreadable, so not a line. Nothing is guessed. |
| Line without a price | Still a line. The rehearsal counts how often this happens. |

## Reading the log

```sh
python -m bil.data.line_logger status --store <store> --book "<name>" --start <first date> --end <last date> \
    [--tips tips.json] [--rehearsal]
```

It prints counts only, never a line, a movement or how many lines stayed the same. `--rehearsal` adds how early lines appear and how many pairs have
prices. It assumes each forecast was stamped at 21:00 ET, the latest time allowed. Without `--tips` (actual tip times by ESPN game ID) the closing count
uses listed starts, which are earlier than real ones, and says so. Every date in the window is counted or listed under `dates_not_assessable`.

`select_lines` does return lines, for the final scoring. Do not call it on real data before the plan's "no early look" rule allows.

## Installing (maintainer, after written approval)

```sh
# Dry run. Add --install only after approval.
scripts/install_line_logger_783_launchd.sh --start <first date> --end <last date> --python <python 3.11 or later>
```

Set `--start` one day before the first date you want counted, because rest needs the date before. The store's path must contain `line-logger`, which
the import guard looks for. It defaults to
`~/Library/Application Support/Basketball Intelligence Lab/line-logger-783/store`. The Mac must be awake: a missed poll is not made up.

To stop it, run `launchctl bootout gui/$(id -u)/com.basketball-intelligence-lab.line-logger-783`. The installer refuses to replace an existing install; to
change it, first move the old `runtime` folder, `venv` and plist aside. Keep the store.

## Not yet known

- Whether ESPN accepts the logger's plain user agent. It has made no live request.
- Whether ESPN keeps showing a pregame line between the listed start and the real tip. If not, some closing lines will be missing; the rehearsal measures this.
- How early lines appear, and whether 90% of games would have both lines.
