# M15 · A late matchup file stopped the live season (#931, #1001)

On 2026-12-28 the 10:38 ET build of the live season failed its data audit. The source's matchup file was still the one of December 27, 14:20 UTC, so the games of December 26 and 27 had no matchups. That made 538 of 10,504 player-games empty (5.1%), just over the limit of 5%. On the nights the source had published, 1% were empty.

The audit now measures that gap on published nights. At most two of the newest nights may be wholly absent, and the step's record names them in `matchup_nights_not_yet_published`. Three or more absent nights now stop the build outright. The 5% limit alone would let three pass late in a season. Holes in a published night still count.

`ops_watchdog` excuses the same two nights. In a longer outage it excuses only the newest night, as before, so it still raises an alert. The model already handles a night without matchups: every nightly build has had one.

Checked on the failed build of December 28: no failures, and December 26 and 27 are named. **Not deployed.** The live runner is pinned at `3728702b`, so it needs the maintainer's word to pick this up. Until then the runner recovers once the source publishes: it tries three times in the morning and again from 14:00 ET.
