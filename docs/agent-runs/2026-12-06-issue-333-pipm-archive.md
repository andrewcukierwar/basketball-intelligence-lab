# Agent run: capture archived published PIPM (#333)

- **Date:** 2026-12-06
- **Status:** Completed (independent review by a fresh Opus Explore subagent; no blockers, its one should-fix and wording points addressed)
- **Related issues:** #333 (parent #328; policy #329, ADR-0054; freeze #332)
- **Branch / commit / PR:** `claude/issue-333-pipm-archive`

## Objective and authorized scope

Audit and capture archived published PIPM tables for post-freeze agreement diagnostics only, following ADR-0052's LEBRON guardrails. ADR-0054 had kept #333 blocked until a capture route was approved. The maintainer asked for #333 to be done on 2026-12-06, after the #332 freeze (`94f426e`). The new ADR-0054 amendment records that request as approval of the two routes the issue names: Internet Archive snapshots and third-party GitHub copies.

## Work completed

- `scripts/capture_pipm_archive.py` reuses the LEBRON Wayback and GitHub capture helpers. It writes raw files and receipts to `data/raw/external/pipm/{wayback,github}/` and a schema-only `data/interim/pipm-schema/manifest.json`. Each entry records its route and provenance tier.
- `tests/test_pipm_capture.py` checks that schemas carry no values, that receipt verification works, and that no live-site URL is listed.
- Docs: a ledger row in `data-sources.md`, the ADR-0054 amendment, a §6 update in `pipm-methodology.md`, and an updated limitation row in `pipm-validation.md`.

## Key decisions and discoveries

- **Audit:**
  - Wayback CDX has `bball-index.com/pipm/`, which has two 200 snapshots from 2018-10 with one 540-row table (Player, Pos, Age, Team, MP, Wins Added, O-PIPM, D-PIPM, PIPM). The table has no season column; its row count matches the 2017–18 count in the GitHub copy (Inferred).
  - `/player-impact-plus-minus/` has 44 distinct stored snapshots of the article page, none with a table. One CDX entry (2025-02-18) redirected to the 2025-03-02 capture; the script now records redirects as unavailable instead of storing them under the wrong timestamp (review finding).
  - Nylon Calculus: the S5 article (Wayback 2018-01-13) links four Google Sheets, and the 2018 BBall Index page links a fifth. All five have Wayback `edit` snapshots (17 in total, 2019–25). Each renders only 4–101 rows of its first tab, so none is usable. One sheet's tab captions include "2018-19 Data", which was not rendered.
  - GitHub search found one copy, `the-pudding/nba-player-data` `input/pipm.csv`: one commit (2018-10-25), 17,614 rows covering 1973–74 to 2017–18. It is secondary tier and the repository has no license.
- **Falsification:** partial. 2018–19 and 2019–20 were not recovered, and nothing overlaps the 2023–26 evaluation seasons. Any agreement diagnostic can only compare descriptive seasons from 2004–05 to 2017–18 (Inferred from BIL's coverage).
- robots.txt: requests went only to the Internet Archive and GitHub. docs.google.com's robots.txt allows `/spreadsheet`; bball-index.com's could not be read.
- The live BBall Index site was not requested. It now serves a Vercel bot checkpoint even for robots.txt.

## Verification performed

| Check | Actual result |
| --- | --- |
| Capture run (main checkout `data/`) | 64 snapshots (64 distinct SHA-256), 1 unavailable (the redirect). All Wayback digests match. |
| `pytest -q tests/test_pipm_capture.py` | 6 passed (including mocked redirect and corrupt-receipt cases) |
| `ruff check`, `ruff format --check` on new files | Pass |
| `pytest -q` (full), `ruff check .`, `ruff format --check .`, `mypy src` | 1230 passed, 15 skipped; all clean |

## Blockers and remaining risks

- The BBall Index terms text is still unreviewed, as in ADR-0052. Use stays private and noncommercial.
- The primary-tier table's season is Inferred from its row count.

## Next actions

- Optional follow-up: a post-freeze agreement diagnostic of descriptive `pipm-classic` against the 2004–05 to 2017–18 copies. It needs name-to-NBA-ID matching for the Pudding rows and would report aggregate statistics only.
