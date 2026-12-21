# Agent run: #674 transaction dates and G League / NCAA rookie priors

- **Date:** 2026-12-16
- **Status:** Awaiting review (criteria 1 and 2 met for NCAA and transactions; the G League route is Inferred blocked, because the `stats.nba.com/stats/` API refused every #673 request (2026-12-17 and 2026-12-20); criterion 3 deferred)
- **Related issues:** #674, #673 (stacked on its branch for the shared `maintainer_capture` helper), #217, #670, #637, #666, #667, #715
- **Branch / commit / PR:** `claude/issue-674-transactions-prenba-priors`, stacked on `claude/issue-673-synergy-ptshot` (PR #716)

## Objective and authorized scope

The maintainer asked Claude to tackle #674, an optional M12 data upgrade. Its criteria:

1. Audit the permitted sources and the crosswalk coverage.
2. Build pinned as-of tables with zero leakage.
3. Evaluate on #637 dev folds and the #666/#667 ablations.

The constraints were:

- agents make no NBA-host requests, so G League goes through an ADR-0051 maintainer capture;
- nothing under `data/` is committed;
- nothing is re-tuned before the 2027-01-01 trial.

## Work completed

- `src/bil/data/pre_nba_pins_674.py` and `pre_nba_priors.py`:
  - 60 pinned SportsDataverse assets: NCAA box 2010–26, `mbb_crosswalk` 2010–26 and `nba_crosswalk` 2002–27;
  - a mirror capture and a verifier;
  - the NCAA → ESPN → NBA ID chain with quarantine rules;
  - as-of NCAA season lines;
  - a maintainer-run G League `leaguegamelog` collector (22 requests) with a validating parser and an as-of reader;
  - debut coverage;
  - `build`, which writes 0444 parquet plus `coverage.json` with input digests.
- `src/bil/data/transaction_coverage.py` audits the team changes in the #670 sidecar against both the raw #217 movement snapshot and the built `roster-events-v2`, including blocks and waives.
- Tests: `tests/test_pre_nba_priors.py` and `tests/test_transaction_coverage.py`, on synthetic fixtures with no network access.
- Docs:
  - the record `docs/research/transactions-prenba-priors-674.md`;
  - ADR-0085;
  - a `docs/data-sources.md` row.
- Private data:
  - `data/raw/pre-nba-674/mirror-2026-12-16/` (manifest `67474ebd…`);
  - `data/processed/pre-nba-674/v1/`, rebuilt in place after the review changed the identity rules. Nothing had pinned the earlier build, and nothing was committed. A G League build goes to `v2/`.
  - `data/processed/pre-nba-674/transaction-coverage-v2.json`.

## Key decisions and discoveries

- **Transactions (Documented from the audit).** No new table was built.
  - `roster-events-v2` gives a usable, unblocked arrival strictly before the first game for:
    - 83.5% of first appearances;
    - 87.3% of in-season moves;
    - 87.0% of offseason moves.
  - The raw snapshot covers 90.2%, 89.2% and 88.3% of the same changes.
  - The gaps are blocked events, same-day moves (about 10% of in-season moves) and anything before 2015-07-01.
- **NCAA identity (Inferred).**
  - The chain uses ID columns only, but the publisher built the ESPN→NBA crosswalk by matching on name, game, team and jersey.
  - Only its `exact_name` and `espn_id_carry` rows are used. 20 ESPN IDs have `fuzzy_jw`, `name_order` or `unmatched` rows, and 18 of them lose every link.
  - The surname check only removes links and is not a wrong-person guard.
  - Result: 825 players and 2,301 lines.
  - Debut coverage is 67–88% from 2018–19 but only 18–34% for 2015–16 to 2017–18, because legacy ESPN college IDs differ from NBA IDs.
  - 0 linked lines end on or after the NBA debut.
  - 8.8% of NCAA box rows have no player ID and are dropped.
- **G League.**
  - No permitted mirror exists, so it needs a maintainer capture.
  - The parser rejects game IDs that don't match `20` + type digit + season start year. That pattern is **Inferred** and the pilot should confirm it.
  - Back-captured rows never pass the strict as-of tier.
- **Terms.** ADR-0085 flags two questions for maintainer confirmation: the stats.ncaa.org terms, and the ESPN-derived crosswalk IDs (the Disney caution, as in #671).

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q tests/test_pre_nba_priors.py tests/test_transaction_coverage.py tests/test_maintainer_capture.py tests/test_synergy_ptshot.py` | 40 passed |
| `uv run ruff check .` / `ruff format --check .` | Clean |
| `uv run mypy src/bil/data` | Clean for the new modules. `mypy src` has 7 pre-existing pyarrow errors (#715). |
| Mirror verify plus NCAA rebuild | Pins match. The rebuilt parquet is deterministic. |
| Independent review (fresh Claude subagent) | First pass: 2 blockers, the audit source and the "IDs only" claim. Focused re-review: both fixed and no blockers remain. Its non-blocking wording and disclosure notes were folded in. |
| G League capture | Not run. The same `/stats/` API refused every #673 PtShot request and both `curl` probes (2026-12-17 and 2026-12-20). |

## Blockers and remaining risks

- CI's mypy step fails on main because mypy is unpinned (#715), so merging waits on that.
- No G League tables exist. The `/stats/` API refuses these requests, and the project does not route around that. The collector stays in place in case access changes.
- The NCAA prior is only as good as the publisher's name-matched crosswalk.
- The G League game-ID prefix rule is Inferred. One off-pattern row, for example from a Showcase game, rejects a whole season. The pilot report should confirm the rule.

## Next actions

1. G League: no route while the `/stats/` API refuses these requests. Revisit if access changes or a permitted mirror appears. The commands are in §4 of the record.
2. Maintainer: confirm or narrow the ADR-0085 terms flags.
3. After the trial freeze, open a criterion-3 evaluation issue covering:
   - rookie priors trained on 2018–19+ debut cohorts, with missingness as an explicit state;
   - post-trade slices via `roster-events-v2`.
