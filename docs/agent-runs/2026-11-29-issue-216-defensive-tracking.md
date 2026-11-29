# Agent run: #216 public defensive tracking refresh audit

- **Date:** 2026-11-29
- **Status:** Review round 1 addressed, awaiting re-review
- **Related issues:** #216, #212, #221, #37, #38, #163
- **Branch / commit / PR:** `claude/issue-216-defensive-tracking-audit` from `origin/main` `7bd3cc1`. No push, no PR.

## Objective and authorized scope

Recheck access, history, linkage, opportunities, schema, current-season availability and capture timing for public defensive tracking, matchup and hustle inputs; inventory 2017–18 to 2025–26 coverage and missingness; specify a versioned contract, fallback and immutable capture plan; deliver a feasible paired cohort or an unavailable result per family. Reuse earlier private captures first, at most about 40 small polite requests, exposed seasons only, no recurring capture, private data only under `data/`.

## Work completed

- [Research doc](../research/defensive-tracking-refresh-audit.md): verdict table, access recheck, source history, coverage and missingness tables, contract, capture plan, approval requests.
- `src/bil/features/defensive_tracking.py`: contract `defensive-tracking-contract-v1` (feature specs, defender-game aggregation, box join with explicit `MISSING`/`ZERO_EXPOSURE`/`INVALID`, season-total rate and later-season rule). `tests/test_defensive_tracking.py`: fixture tests, no network (19 after the review rounds).
- `scripts/audit_defensive_tracking_refresh.py`: offline profiler that runs the contract join on the private exposed data. Aggregate output in `docs/research/defensive-tracking-refresh-audit-counts-r2.json` (round 2; replaces the first counts file), 24-file pin ledger in `docs/research/defensive-tracking-refresh-assets.csv`.
- `docs/data-sources.md`: one sentence and link on the tracking row.
- New private capture `data/raw/defensive-tracking-refresh-2026-11-29/` (35 logical requests, log in `request-log.tsv`). Not committed.

## Key decisions and discoveries

- **Verdicts.** Matchups: feasible retrospective paired cohort (training 159,691 of 160,241 defender-games; inference 84,601 of 84,760), with retrospective, commit-dated snapshots (timestamp unverified; Inferred) only for 2025–26 regular season at coarse cadence. No strict as-of tier exists until a prospective project capture. Rim and hustle: feasible season-level priors for strictly later seasons only. Defend-distance, closest-defender and optical features: unavailable.
- **Reproduction.** The contract join reproduces #37's 2017–18 to 2022–23 counts exactly (159,691; 154,455 with positive FGA).
- **Revisions are real.** The October 2026 SportsDataverse rebuild differs from Shufinskiy's April 2026 snapshot on 172 of 1,230 games in 2025–26 (and 582 games in 2024–25). Earlier Shufinskiy snapshots never changed a prior row. The mirror deletes each 2026–27 asset when it refreshes it.
- **Access.** `nba.com/robots.txt` disallows `ClaudeBot`, `Claude-Web` and `anthropic-ai`. No NBA data endpoint was requested. Recorded as a block, not circumvented.
- **Missingness.** Absent hustle rows are concentrated in reserves under 10 minutes per game (4.7% training, 2.3% inference); matchup absences are under 0.8% everywhere; rim has none. The contract forbids imputing zero.
- **Rejected.** Reading 2026–27 asset schema through a parquet footer range request (no parquet reader installed, and footer statistics could expose values). Fetching the other `player_tracking_*` families (out of scope; inventoried only). Adding an ADR (left to the maintainer's approval).

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | 636 passed, 3 skipped, 2 warnings |
| `uv run ruff check .` | Pass |
| `uv run ruff format --check .` | Pass (402 files) |
| `uv run mypy src` | Pass (86 files); `mypy` on the new script also passed |
| Profiler rerun twice | Byte-identical output; it first exposed a tie-break nondeterminism in the role proxy, since fixed |
| Training-window reproduction of #37 | Exact match (159,691 / 160,241; 154,455) |
| Independent review | Round 1 by the coordinator: two blockers, fixed in the follow-up commit (see below); no re-review yet |

## Blockers and remaining risks

- No independent review yet (required by AGENTS.md for material work).
- The 2026–27 schema and values are unverified by design. The role proxy comes from the matchup file's listed positions and is **Inferred**.
- Commit-dated (retrospective, Inferred) coverage is one regular season plus an unmeasured partial 2024–25; none of it is strict as-of. A strict as-of variant of the defensive SPM must wait for a prospective capture.

## Next actions

- **Maintainer:** decide the approval items in the research doc (recurring capture, direct NBA access stance, tiering for #221, other aggregate families, ADR).
- **#221:** use the contract and the retrospective paired cohort; report the commit-dated 2025–26 subset (retrospective, Inferred) separately as a sensitivity.
- **Review:** fresh-context review of the diff, then reconcile follow-ups in GitHub.

## Review round 1 (follow-up commit)

- **B1 fixed.** `season_total_rate` now requires validated `Season` source and target values and raises unless source is strictly earlier (`Season.from_end_year` and `from_label` stop start-year/end-year mixups). Added `Tier`, `PairRow.tier/visible_from` and `rows_as_of` (default admits only `CAPTURED`), and `sum_observed`. The doc now says exactly which rules the module enforces and which are obligations for #221.
- **B2 fixed.** Commit dates are relabeled "retrospective, commit-dated (timestamp unverified; Inferred)", not a strict tier. The incorrect "upper bound" claim is corrected. Only a prospective project capture earns a strict tier. Approval item 3 updated.
- **Nonblocking addressed:** unmeasured 2024–25 coverage and the playoffs commits stated; added/dropped key figures reported (2025–26 regular: 146 and 57 keys, 87 games); the profiler emits `revision` figures in the counts JSON (new file `-r2`; first file removed because the doc's figures must reproduce); revision rule is now one rule (first capture primary, later versions stored as sensitivity, covering added and dropped rows); box-input pinning gap and unhashed JSONs noted; schema claim says names only; the profiler classes null minutes separately, detects NaN counters and raises on duplicate player rows; extra tests (same-season rejection, tier filter, `sum_observed`, invalid join availability, unknown rate name, non-finite possessions); capture abort rule reworded; cadence labeled Inferred.
- **Review items 7 and 10:** noted as known limitations without code changes: the role proxy comes from the audited matchup file's own `off_position`, so role-by-missingness is not independent of matchup coverage (item 7), and an offensive player with a 0-minute box line poisons the defender's whole game (item 10; 2 training rejections). Standing limitations: the role proxy is Inferred, the 2026–27 schema is unverified, and no result is strict as-of until a prospective capture exists.

## Review round 2 (lead session)

- R1 (blocker): `rows_as_of` used `visible_from <= origin`, so a capture made on the origin date could admit that day's games, including the target game. The cutoff is now strict (`<`), matching `game_date < as_of` elsewhere, with a boundary test.
- R2 (blocker): stale "strict as-of" and `dated` wording in this handoff corrected to "retrospective, commit-dated (Inferred)".
- `Season` now rejects non-integer and boolean start years.
- Deferred nonblocking items: `DefenderGame` does not carry the tier set after aggregation; a raw end year passed as the *target* `Season` can still pass the gate (only the labelled constructors protect against it); `PairRow` does not validate `tier` against `visible_from`.
