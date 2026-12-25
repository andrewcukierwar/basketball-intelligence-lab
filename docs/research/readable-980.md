# Running the private pre-tip recorder (#980)

After #977, the maintainer authorized scheduled private recording through the end of
the 2026–27 regular season. This supersedes the **manual execution** restriction in
[#977](readable-977.md), not its sampling rule. The first two records were manual.
The scheduled sample starts with the first compatible edition observed after install;
no retrospective fills or replacements. Report automated and manual coverage separately.

## What runs

- Separate user LaunchAgent `com.basketball-intelligence-lab.readable-977`, at load
  and every 300 seconds while logged in. No wake guarantee. No publication or network
  requirement. Does not change production, the v3 job, or their source data.
- `scripts/record_readable_980.py` checks the current New York date, export key and
  v2 readiness before importing model code. A stale edition, a missing paired archive
  or an already processed refresh needs no model run. A failed sample does not advance
  the marker. No retries after tip. Only verified, matching editions are eligible.
- Last scheduled regular-season date from the Dec 25 schedule: **April 11, 2027**.
  Later wakes return before reading the data. When launchd supplies this job's exact
  service name, it also requests disable and bootout of this label only. This cleanup
  is best effort; the date guard works independently. Keep receipts and logs.
- A sleeping Mac, unmounted drive, delayed inputs, or missing paired refresh can cost
  games. Compare coverage with the full schedule, not only the saved attempts. Tip
  checks use scheduled times, not observed jump balls. Do not move the cutoff, backfill
  or equate the paired sample with T−30.

## Local operations

```sh
label=com.basketball-intelligence-lab.readable-977
app="$HOME/Library/Application Support/Basketball Intelligence Lab/readable-977"
target="gui/$(id -u)/$label"
launchctl print "$target"
tail -20 "$app/agent.log" "$app/agent.err"
```

The private support folder holds the staged plist, gate, last successful manifest hash,
logs and a frozen `runtime` (`git archive b83a7c16 src pyproject.toml uv.lock README.md`,
`uv sync --locked --offline --no-install-project --extra pilot --extra rapm --extra openrapm --python 3.14`).
The Python path is this runtime's `src`, not the editable checkout. Four path arguments are the
runner root, v3 lab root, existing private output folder on the Mini SSD and local marker, followed by the fixed `--end 2027-04-11`.
The staged plist specifies all paths, process umask 077 and single-thread limits. Do not
point at any untrusted pickles or replace the runtime mid-study.

To stop early, boot out **only this label** and move its plist out of `~/Library/LaunchAgents`
so it will not return at login. Leave the private records and other agents intact.

```sh
launchctl bootout "$target"
mv -n "$HOME/Library/LaunchAgents/$label.plist" "$app/retired.plist"
```
