# 2026-12-23: Salaries on the trade and contract page (#802)

- **Objective.** The maintainer approved the public GitHub salary file that #802 had left out.
- **Done.** `bil.data.contracts_802` fetches one pinned file into the runner's output folder. The page starts from real contracts, fills in the team's other salaries and shows whole payrolls in a trade. Decision: ADR-0113.
- **Data.** 559 rows as of November 18, 2026. Sixteen players appear twice: money owed by an old team and the current contract. Eleven players have changed teams since; their pay counts for the new team. Nineteen paid players are missing from the night's list, mostly injured; their pay counts for the file's team. Three paid players without an ID were matched by hand; four stay as team money.
- **Limits.** Unlicensed, private use only, so a public site must leave it out. No bonuses, options or later signings.
- **Next.** The maintainer's feedback on the local site; #874 waits for it.
