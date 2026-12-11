# Coaching appointment pilot for #524

The scoped branch is `codex/issue-524-coaching-ledger`, based on
`d108bc1`. The [report](../research/game-context-coaching-pilot.md)
records the dated sources, exact coverage, model results, and commands.

The team checked local ESPN schedules, game JSON, SDV coaching and
box schemas, contemporary articles, and team media guides. The SDV
coach release pins 27 annual Parquets for identity checks. It has no
game-level availability dates. The pilot uses 39 dated intervals, masks
documented substitute games, and requires a known date strictly before
the game. It preserves tenure through a same-person status change.

The source review identified five interim-to-permanent continuations, two
citations to replace, and a missing Jason Kidd absence. The revised pins
include the five continuations and exclude two confirmed Kidd stand-ins
in January 2022 and November 2023. The new ledger matched all 32 cited
absence dates to games with null coach fields and preserved tenure at all
seven recorded status conversions.

The rebuild adds 10,316 documented historical appointment rows
(18.2% of the requested historical scope) and 117 retrospective
2026–27 rows. It reproduces every non-coach value and the full Parquet
schema from #488. The paired 407-game margin and win forecasts are
inconclusive. Two documented Minnesota changes have complete ten-game
pace and 3PA windows.

Ruff, formatting, mypy, 12 focused tests, the full pinned rebuild and
the diagnostic passed locally. The local evidence is
`data/processed/game-context-v3-coach-reviewed-r2` with the summary
`validation.json`. The pilot leaves #524 open. Complete game-level
witnesses and an authoritative prospective collection remain unavailable.
