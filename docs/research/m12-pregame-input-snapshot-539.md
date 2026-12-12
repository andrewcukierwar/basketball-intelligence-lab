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

## Nov 27–30 replay (original receipt bytes, no outcomes)

Rebuilt from the #55 schedule/report archive (digests verified by
`load_snapshot`/`load_game_report`), the four pinned Bill Mill roster objects
(SHA-256 verified, 526/527 rows), and `NBA_Player_Movement.json` objects from
the local-capture store. The archive holds one schedule revision per day, so
moved-tip handling is exercised synthetically; the five movement events
reachable by origin in synthetic tests cover trades/call-ups.

| Day (ET) | Expected | Schedule ≤ origin | Both teams usable | Team fallbacks |
| --- | ---: | ---: | ---: | --- |
| Nov 27 | 11 | 4 | 1 | 7 games `schedule_not_available_at_origin`; 3 teams alias-gated |
| Nov 28 | 5 | 5 | 3 | 1 alias-gated; 1 `unusable_team_submission` (MIL, `unattributed_reason_row`) |
| Nov 29 | 10 | 10 | 6 | 4 alias-gated |
| Nov 30 | 7 | 7 | 5 | 2 alias-gated |
| **Total** | **33** | **26** | **15** | 41/66 team-games usable |

**Change from the #170 funnel, explained.** The 26 schedule-eligible games
reproduce exactly (the Nov 27 schedule manifest was retrieved
2026-11-28T01:59:30Z, after seven Nov 27 origins). The #170 runner reported
25/26 both-teams usable retrospectively, applying the ADR-0051 alias ledger
unconditionally when building the pragmatic roster. At the registered
origin, that ledger's approval clock (2026-12-01T21:00Z) is after every
Nov 27–30 origin, so the five alias players (DAL, LAC, ORL, POR, SAS) are
recorded unknown and their ten team-games fall back
`roster_unknown_players`: 15/26 schedule-eligible games (41/52 eligible
team-games) usable. The one invalid MIL submission reproduces in both
counts. All 4,782 loaded movement events were first observed
2026-12-02T03:09Z, after every origin in the window, so zero movements were
applied or unmatched — the window witnesses no trade/call-up at origin.
Bill Mill `project_observed_at` is null for all four objects, so their
available clock here is the publisher `Last-Modified` (~12:45Z): a documented
development-scenario bound, not a local receipt.

## Validation capture (outcome-blind)

Candidates were ordered by receipt timestamp only, after the Nov 27–30
window (2026-11-30 23:59:59 ET), requiring all 30 teams structurally
complete; no outcome was read in selecting it. The earliest is the Dec 1
one-off Bill Mill roster, retrieved 2026-12-01T19:41:00Z: digest
`9085a2e2…bfc115` matches its receipt, 30/30 pragmatic-complete teams, zero
unresolved players, all five ADR-0051 aliases applied at build. Run through
the same builder, Dec 1 has 8 expected games, 8 schedule-eligible, 5
both-teams usable (13/16 teams); the three fallbacks are
`unattributed_reason_row` invalid submissions (ATL, CHI, MIN) — the same
parser limitation class as MIL on Nov 28, recorded rather than repaired
here. Aliases are approved (21:00Z) before Dec 1 origins, so no Dec 1 team
is alias-gated.

## Limitations

- Alias evidence existed in Nov 28/29 reports themselves, but the only
  code-level ledger is ADR-0051 with a Dec 1 approval clock; earlier dated
  evidence would need its own pinned alias input with that clock.
- Bill Mill Nov 27–30 objects have no local receipt clock (above); a
  prospective cohort needs timestamped local roster receipts, and movement
  receipts that precede origins.
- One schedule revision per archived day: multi-revision audit and moved-tip
  behaviour are verified synthetically only.
- `#44` starter/box capture is untouched and remains separate; this snapshot
  is inputs-only for the #170/#542 minutes lineage, not a forecast.
