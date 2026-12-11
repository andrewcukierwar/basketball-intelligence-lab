# Complete the historical venue ledger for #488

The final #488 scope is recorded in the [maintainer decision](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/488#issuecomment-7628346999). Coaching moved to #524, COVID attendance is descriptive, and prospective capture remains #483.

The v3 build fills 272 missing venues using six team-season rules and 19
game-specific rows. The two international series and the two post-Katrina
home venues were checked against canonical schedule IDs and independent
sources. The seven recent ESPN rows matched the pinned dates, teams and
scores. The four corrupt 2019–20 ESPN venues use independent sources.
Existing named venues retain their original venue labels.

Local artifact `data/processed/game-context-v3-release` has 32,532 named
games and 65,064 team-games with coordinates. Travel distance is populated
on all 64,287 rows with a previous game. The four international games are
neutral on both sides. The 1,171 COVID attendance strata are complete.
A second build reproduced the manifest and Parquet digest.
The paired replay is summarized in
[the research report](../research/m12-data-remediation.md).

Branch `codex/issue-488-venue-coverage` started at `57ec968`.
Ruff, its formatting check, mypy, 11 focused tests, and the full data
replay passed locally. Full repository pytest and the GitHub CI gate
run against the submitted change.
