# Agent run: #524 pregame and game-night coach columns

- **Date:** 2026-12-11
- **Status:** Completed; independent re-review passed; PR pending
- **Related issues:** #524
- **Branch / commit / PR:** `claude/issue-524-game-night-coach`

## Objective and authorized scope

After PR #533, the maintainer pointed out that documented absences should
name the coach who actually coached, for example Walton for Kerr in 2015–16.
They approved two columns: a pregame coach and a game-night coach. They also
asked for continued autonomous work with free use of the Ember swarm.

## Work completed

- **Code** (`src/bil/data/game_context.py`):
  - `coach_at` is replaced by `pregame_coach` and `game_night_coach`.
  - `pregame_coach` uses only information public before the game date. It
    falls back to the outgoing appointment on a same-day change. It uses a
    stand-in only when the stand-in was public before the game date.
  - `game_night_coach` ignores `known_on` and returns the stand-in on
    absence dates.
  - The build adds the columns `coach_role`, `game_night_coach_id`,
    `game_night_coach_name`, `game_night_coach_source` and
    `game_night_coach_role`.
  - `load_coaches` validates `acting_coaches` and null-ID appointments
    (`identity_gap`). It requires string IDs and pairs each ID with an
    integer identity year.
- **Validator** (`scripts/game_context_coach_validate.py`):
  - The identity audit now covers stand-ins.
  - The replay excludes stand-in rows, which have no tenure.
  - Coverage is reported for both columns.
- **Ledger:** 282 records. The five identity-gap appointments were added from
  the #533 swarm evidence with a null ID. All 229 absences now have an
  `acting_coaches` entry.
- **Swarm:**
  - 26 Ember researchers covered 25 franchises with absences, plus the Lakers'
    2004–05 Tomjanovich absences.
  - 26 fresh Ember verifiers re-fetched every citation: 12 passed and 14
    fixed, with 55 corrections, 54 of them `known_on` moved later.
  - A merge script enforces the invariants: owning appointment, banned
    domains, exact identity row, `known_on` not after the game. The prompts,
    outputs, verifier reports and merge script are kept privately in
    `data/processed/game-context-v3-coach-full-v3/acting-swarm-evidence/`.
  - A random 15-entry spot-check found 5 problems in multi-game stretches.
    15 strict Ember recheckers then re-examined all 145 entries with an
    earlier `known_on` or a shared source. They corrected 92: 83 sources
    were replaced and 14 `known_on` dates moved later. The evidence is in
    `.../acting-recheck-evidence/`. Seven 2005 Dallas entries that still
    cited the March episode were re-cited to the January 19 report of the
    stretch.
  - A second random spot-check of 15 other entries found no violation of
    the written rule. Two failures were disclosed stretch citations. Two
    objected to open-ended assignments, which the rule deliberately
    accepts.
- **Docs:**
  - ADR-0075 in `docs/DECISIONS.md`;
  - `docs/research/game-context-coaching-pilot.md`, rewritten for the two
    columns;
  - `docs/research/game-context-ledger.md`, link text updated.

## Key decisions and discoveries

- **Leak fixed.** PR #533 nulled the pregame coach on an absence even when
  the absence was first reported on the game date. Now 91 such games keep the
  appointed coach pregame. 138 stand-ins were public before the game date and
  are the pregame coach. After the recheck, these counts are 100 and 129.
- **Same-day changes.** The 18 same-day changes keep the outgoing coach
  pregame. A firing announced before the game date with the successor named
  on the game date would show the outgoing coach. That is less information,
  not a leak.
- **Conservative manual overrides in the merge script:**
  - Milwaukee 2024-01-27: `known_on` was set to the game date, because Rivers
    was hired on Jan 26 after the Jan 23 interim notice.
  - Houston 2022-12-11: the absence was re-cited to that game's recap. The old
    citation was the next game's recap.
- **Null IDs.** Seven stand-ins have no same-team identity row and keep a
  null ID: Fizdale for six Lakers games and Duncan for one Spurs game.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | 1832 passed, 3 skipped |
| `ruff check .`, `ruff format --check .`, `mypy src` | Pass |
| Rebuild `data/processed/game-context-v4-coach-two-column` (and `-r2` after review fixes) | Byte-identical parquet, SHA `85cfb5b0…d4b1` |
| Rebuild `-r3` after the strict recheck (ledger SHA `6f1044da…e3b`) | 65,064 rows, with no non-coach differences from #533 |
| `scripts/game_context_coach_validate.py` | Historical coverage 56,684/56,684 in both columns, with IDs for 56,527 pregame and 56,522 game-night. 2026–27: 684/684 |
| Leak audit, run as an ad hoc script on `-r3` | 0 of 60,680 pregame rows trace to an entry with `known_on` ≥ game date |
| Non-coach columns compared with the #533 build | Zero differences, using a bidirectional `EXCEPT ALL` |
| Replay (`-r3`) | n = 4,816. RMSE +0.009 [−0.021, +0.039]. Log loss +0.0012 [−0.0008, +0.0031] |
| Independent code review (Ember, fresh context) | Found 3 blockers: role dropped for an unknown stand-in, int IDs accepted, missing acting keys crashing downstream. Also 4 suggestions. All were fixed, with tests added |

## Blockers and remaining risks

- Sixteen game-night citations describe a stretch rather than the single game.
- Absences remain a lower bound. Undocumented absences show the appointed
  coach in both columns.
- Seven null-ID stand-ins and five null-ID appointments are left. A second
  identity source would be needed to fill them.
- All coverage is retrospective. Prospective receipts are #483.

## Next actions

- Run a focused re-review of the fixes, then open the PR, wait for CI and
  merge. After that, update #524.
- An absence-discovery sweep of the COVID era and Larry Brown's 2004–05
  season would raise the lower bound.
