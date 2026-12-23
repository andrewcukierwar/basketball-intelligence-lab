# Issue #907: remove old runs, start the main build at 8:00

- **Issue / branch:** #907, `claude/live-retention`. Decision: ADR-0115.
- **Evidence class:** none; no model, forecast or rating changes.

## Done

- After each nightly build, `bil.live.prune` removes the large files of runs older than the newest 14 days with a build, or 7 days if the drive has under 40 GB free. Sealed exports, signatures, receipts, captures, inputs and logs always stay.
- The main build starts at 8:08 New York time instead of 5:08. If the source is late it looks again every half hour, and from 14:00 it also retries whatever failed in the morning. Refreshes before games are unchanged.
- `python -m bil.live.prune --live OUTPUT` lists what would go and removes nothing.

## Findings

- A nightly run is far larger than what must stay: 16 to 18 MB stay of a night, 2 MB of a refresh.
- Real runs hold links into reviewed data. Removing a folder removes the link and never follows it; a test covers this.
- An independent review showed that the first version deleted too readily: folders it did not recognize, the night behind a damaged refresh, and files behind a linked `runs` folder. Now only files on a fixed list go, from runs that the runner made, and in doubt nothing goes.
- On 2026-12-23 there was nothing to remove yet.

## Next

- Reinstall the launchd job at the merged revision. The day's night must be made by the same code before a refresh continues it.
