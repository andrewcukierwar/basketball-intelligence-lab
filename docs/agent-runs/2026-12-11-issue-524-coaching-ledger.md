# Coaching appointment pilot for #524

The scoped branch is `codex/issue-524-coaching-ledger`, based on
`d108bc1`. The [report](../research/game-context-coaching-pilot.md)
records the dated sources, exact coverage, model results, and commands.

The team checked local ESPN schedules, game JSON, SDV coaching and
box schemas, contemporary articles, and team media guides. The SDV
coach release pins 27 annual Parquets for identity checks. It has no
game-level availability dates. The pilot uses 34 dated intervals, masks
documented substitute games, and requires a known date strictly before
the game. It preserves tenure through a same-person status change.

The rebuild adds 9,553 documented historical appointment rows
(16.9% of the requested historical scope) and 22 retrospective
2026–27 rows. It reproduces every non-coach value and the full Parquet
schema from #488. The paired 394-game margin and win forecasts are
inconclusive. Two documented Minnesota changes have complete ten-game
pace and 3PA windows.

Ruff, formatting, mypy, 12 focused tests, the full pinned rebuild and
the diagnostic passed locally. The local evidence is
`data/processed/game-context-v3-coach-reviewed` with the summary
`validation.json`. The pilot leaves #524 open. Complete game-level
witnesses and an authoritative prospective collection remain unavailable.
