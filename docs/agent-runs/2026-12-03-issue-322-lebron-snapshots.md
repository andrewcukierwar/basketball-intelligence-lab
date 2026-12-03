# Agent run: published LEBRON snapshots (#322)

- **Date:** 2026-12-03
- **Status:** Capture in progress, awaiting review
- **Related issues:** #46, #322, #316, #318
- **Branch / commit / PR:** `claude/issue-46-lebron-capture`. The PR is linked from #322.

## Objective and authorized scope

The maintainer asked agents to be scrappy in finding BBall Index LEBRON data: search the Internet Archive and other sources, and supply a script the maintainer can run locally against the live site. ADR-0052 still forbids reading published values before the #318 freeze.

## Work completed

- **`scripts/capture_lebron_wayback.py`:**
  - Captures every distinct HTTP-200 Wayback snapshot of eight LEBRON pages, in raw `id_` mode, with receipts.
  - Rejects archive outage pages.
  - Writes a schema-only `manifest.json`.
- **`scripts/capture_lebron_github.py`:** captures every distinct git version of public third-party LEBRON CSVs (10 repositories), with commit receipts and a schema-only manifest.
- **`scripts/capture_lebron_live.py`:** a maintainer-run headless-browser capture of the live app's JSON responses. Its `endpoints.json` holds only URLs and shapes.
- **`scripts/lebron_capture_common.py`:** value-safe schema helpers, atomic writes, and Wayback digest and git blob checks.
- **Docs:**
  - Spec: adds S9, the archived box-prior page, which documents per-archetype padding values. Padding variant (ii) becomes the primary.
  - Adds the ADR-0052 amendment and the matching rights-ledger amendment.
  - Updates #316 and #318 accordingly.

## Key decisions and discoveries

- **The Wayback Machine holds full HTML tables:**
  - `lebron-database` at launch (2020-12-27): 5,370 player-seasons, 2009–10 to 2019–20, keyed by `bref_id`, with LEBRON, O, D and Wins Added.
  - About 30 distinct snapshots through 2025, so restatements can be traced.
  - Near-daily in-season pages for 2020–21 and 2021–22.
  - The box-prior page (the 2021-02-24 capture is truncated at 1 MB), plus multi-year and playoff pages.
- **GitHub copies:** `gabriel1200/site_Data` `lebron.csv` has 285 commits (2023-07-01 to 2026-12-03), which gives near-daily as-published values for the evaluation seasons. Its script fetches a BBall Index CSV download URL kept in a gitignored file. `nbarapm.com/load/lebron` serves LEBRON JSON, but nbarapm's robots.txt disallows `/load/`. It is not captured, and the GitHub history covers the same data.
- **Linked Google Sheets:**
  - Three return 401 or 410.
  - One public sheet holds only a "READ ME NEW APP" notice.
- **Pre-freeze exposure:**
  - What happened: an early text extraction printed about 20 rows of 2014–15 boxLEBRON values.
  - Disclosure: recorded on #322 and #318.
  - Since then: all extraction has been schema-only.

## Verification performed

| Check | Actual result |
| --- | --- |
| `ruff check` / `ruff format --check` on both scripts | Pass |
| Wayback capture | Running. Counts go in the PR when it finishes. |
| Live script | Not run: maintainer-run by design |
| Independent review | A fresh Opus reviewer found four blockers: the manifests could leak values; the spec §6 and ADR read rule contradicted the new routes; the terms precondition was ambiguous; nbarapm and the GitHub copies lacked rights coverage. The fixes are value-safe helpers checked by synthetic leak tests, schema output to `data/interim/bball-index-schema/`, a rewritten ADR and §6, and nbarapm removed. Both captures were stopped before writing any manifest and were rerun. |

## Next actions

- The maintainer runs `capture_lebron_live.py` and shares `endpoints.json`.
- An agent then writes a direct, all-season fetcher if needed.
