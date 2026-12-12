# #539 — M12 T−30 per-game input snapshot

**Original engineering · [#539](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/539) (M12.1.2) · contract [m12-contract.md](m12-contract.md) §Pregame · frozen controls [#170 availability-minutes protocol](availability-minutes-protocol.md), [#282 roster follow-up](epm-roster-source-follow-up.md)**

## What shipped

`src/bil/data/m12_pregame_snapshot.py` joins, per game, the witnessed schedule
revision visible at the registered origin (scheduled tip − 30 min, freeze
tip − 25), the as-of roster (dated snapshot plus timestamped movements,
including trades and call-ups, plus the ADR-0051 alias ledger gated by its
approval clock), and the selected #55 injury report. It emits one immutable
`GameInputSnapshot` per expected game — including games whose inputs fall
back — with publication/receipt clocks, digests, unknown players and a named
fallback reason per team. It fits no minutes, and reads no outcomes, ratings,
market quotes, final boxes or later starter news; there is no starter,
score, margin or market field, so later (#489) starter information cannot
enter this snapshot and mutating later records leaves the selected inputs
unchanged (tested). Per-player `weight` is only the fixed #170 status
mapping; a player unlisted in a verified complete submission is recorded
`unlisted` (weight 1.0), never as a printed status, and a fallback team
records `unknown`/null weight for downstream baseline use.

Eligibility mirrors the frozen #170 paths exactly: report publication and
receipt must be < 24 h old and `<= origin`, schedule digest must equal the
selected revision, the latest publication wins and a tie fails closed
(`forecast_minutes`); roster snapshot and movements must be effective and
known by origin, applied in `(snapshot.effective, origin]`
(`roster_at`/`pragmatic_roster_at`, unmatched movements logged); a team
submission is usable only when `reported`/`no_injuries` with no issues, and
report names match only within the reported team under the frozen
`_report_player_key` normalization (accents, hyphen spacing; no reordering,
no fuzzy matching). Stale reports, unsubmitted teams, moved tips, late
transactions, ambiguous crosswalks and alias-not-yet-approved players each
fall back for that team with a distinct reason; synthetic tests exercise
every path.

**Evidence basis (enforced in code).** A roster enters only as `RosterInput`.
`local_receipt` requires both the publisher `published_at` clock and the
local `captured_at` clock, with `captured_at` equal to the snapshot's
available clock. A `publisher_proxy` roster (publisher clock only, no local
capture) and a bare `RosterSnapshot` (recorded `unwitnessed`) are rejected
by the default strict mode with `roster_unwitnessed_publisher_proxy`.
`allow_publisher_proxy_roster=True` runs an explicitly labelled
`retrospective_scenario`: inputs may resolve at team level
(`scenario_usable`) but `usable`/`strict_usable` stay false, and coverage
reports strict and scenario counts on separate denominators, never summed.

## Reproducing the replay

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" scripts/replay_m12_snapshot_539.py \
  --output /tmp/replay539.json
```

The script (no writes to any private tree; `--output` must be outside the
repo) reads the #55 schedule/report archive digests, the pinned Bill Mill
roster objects (basis taken from each object's manifest
`project_observed_at`), and local-capture movement objects; it reads no
outcomes.

## Nov 27–30 funnel (both denominators)

| Day (ET) | Expected | Schedule ≤ origin | Strict both-usable (default) | Scenario both-usable (retrospective only) |
| --- | ---: | ---: | ---: | ---: |
| Nov 27 | 11 | 4 | 0 | 1 |
| Nov 28 | 5 | 5 | 0 | 3 |
| Nov 29 | 10 | 10 | 0 | 6 |
| Nov 30 | 7 | 7 | 0 | 5 |
| **Total** | **33** | **26** | **0** | **15** |

Strict default: 0/26 schedule-eligible games (0/52 eligible team-games) —
every Nov roster object has `project_observed_at: null`, so all four are
`publisher_proxy` and unwitnessed; 26 games fall back
`roster_unwitnessed_publisher_proxy` and 7 Nov 27 games fall back
`schedule_not_available_at_origin` (that day's schedule manifest was
retrieved 2026-11-28T01:59:30Z, after seven origins — the 26 figure
reproduces the #170 eligible count exactly). Retrospective scenario
(explicit opt-in, never strict): 15/26 both scenario-usable, 41/52 eligible
team-games; fallbacks are 10 alias-gated team-games (ADR-0051 approval
2026-12-01T21:00Z postdates every Nov origin, unlike the #170 runner's
retrospective unconditional alias application, hence the drop from its
25/26) plus 1 MIL `unattributed_reason_row` submission, which reproduces in
both counts. All 4,782 loaded movement events were first observed
2026-12-02T03:09Z, after every origin: zero applied, zero unmatched in-window.

## Validation capture (outcome-blind, local receipt)

Candidates after the window (2026-11-30 23:59:59 ET) were ordered by
receipt timestamp with `require_local_receipt=True` and all 30 teams
required; no outcome was read. The earliest is the Dec 1 Bill Mill roster:
published 2026-12-01T12:46:16Z, locally captured 19:41:00.512497Z, digest
`9085a2e2…bfc115` matching its receipt, 30/30 complete, zero unresolved.
Strict Dec 1: 8 expected, 8 schedule-eligible, **5 both strict-usable**
(13/16 teams); the 3 fallbacks are `unattributed_reason_row` invalid
submissions (ATL, CHI, MIN) — the same parser limitation class as MIL
Nov 28, recorded not repaired. Aliases are approved before Dec 1 origins,
so no Dec 1 team is alias-gated.

## Limitations

- Nov 27–30 rosters are publisher-proxy only: strictly usable coverage in
  that window is zero by construction, and the scenario numbers above are
  retrospective diagnostics, not strict evidence.
- Alias evidence existed in Nov 28/29 reports themselves, but the only
  code-level ledger is ADR-0051 with a Dec 1 approval clock; earlier dated
  evidence would need its own pinned alias input with that clock.
- One schedule revision per archived day: multi-revision audit and moved-tip
  behaviour are verified synthetically only; movement application likewise
  has no at-origin receipt in the replay window.
- `#44` starter/box capture is untouched and remains separate; this snapshot
  is inputs-only for the #170/#542 minutes lineage, not a forecast.

## Schedule changes

Start with the earliest receipt and move the deadline only when a revision
arrives by the current origin. If it moves tip so early that its own origin
has already passed, mark that game unavailable. A later postponement cannot
reopen a frozen origin. Apply the #542 post-origin invalidation rule separately
during scoring, without rewriting these inputs.
