# Agent run: #216 public defensive tracking refresh audit

- **Date:** 2026-11-29
- **Status:** Awaiting review (no independent review run yet)
- **Related issues:** #216, #212, #221, #37, #38, #163
- **Branch / commit / PR:** `claude/issue-216-defensive-tracking-audit` from `origin/main` `7bd3cc1`. No push, no PR.

## Objective and authorized scope

Recheck access, history, linkage, opportunities, schema, current-season availability and capture timing for public defensive tracking, matchup and hustle inputs; inventory 2017–18 to 2025–26 coverage and missingness; specify a versioned contract, fallback and immutable capture plan; deliver a feasible paired cohort or an unavailable result per family. Reuse earlier private captures first, at most about 40 small polite requests, exposed seasons only, no recurring capture, private data only under `data/`.

## Work completed

- [Research doc](../research/defensive-tracking-refresh-audit.md): verdict table, access recheck, source history, coverage and missingness tables, contract, capture plan, approval requests.
- `src/bil/features/defensive_tracking.py`: contract `defensive-tracking-contract-v1` (feature specs, defender-game aggregation, box join with explicit `MISSING`/`ZERO_EXPOSURE`/`INVALID`, season-total rate and later-season rule). `tests/test_defensive_tracking.py`: 12 fixture tests, no network.
- `scripts/audit_defensive_tracking_refresh.py`: offline profiler that runs the contract join on the private exposed data. Aggregate output in `docs/research/defensive-tracking-refresh-audit-counts.json`, 24-file pin ledger in `docs/research/defensive-tracking-refresh-assets.csv`.
- `docs/data-sources.md`: one sentence and link on the tracking row.
- New private capture `data/raw/defensive-tracking-refresh-2026-11-29/` (35 logical requests, log in `request-log.tsv`). Not committed.

## Key decisions and discoveries

- **Verdicts.** Matchups: feasible retrospective paired cohort (training 159,691 of 160,241 defender-games; inference 84,601 of 84,760), strict as-of only for 2025–26 regular season at coarse cadence. Rim and hustle: feasible season-level priors for strictly later seasons only. Defend-distance, closest-defender and optical features: unavailable.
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
| Independent review | Not run |

## Blockers and remaining risks

- No independent review yet (required by AGENTS.md for material work).
- The 2026–27 schema and values are unverified by design. The role proxy comes from the matchup file's listed positions and is **Inferred**.
- Strict as-of coverage is one regular season plus a partial 2024–25. A strict as-of variant of the defensive SPM must wait for a prospective capture.

## Next actions

- **Maintainer:** decide the approval items in the research doc (recurring capture, direct NBA access stance, tiering for #221, other aggregate families, ADR).
- **#221:** use the contract and the retrospective paired cohort; report the `dated` 2025–26 subset separately.
- **Review:** fresh-context review of the diff, then reconcile follow-ups in GitHub.
