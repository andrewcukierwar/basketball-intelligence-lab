# Agent run: direct NBA capture feasibility and alternate registration draft (#214)

- **Date:** 2026-11-29
- **Status:** Awaiting independent review and maintainer decisions. The verdict is **unavailable** for agent capture and for an archive-independent route under the frozen adapter.
- **Related issues:** #214, #219, #191 / ADR-0047, #133, #160, #167, #212
- **Branch / commit / PR:** `claude/issue-214-direct-capture-feasibility`, from `origin/main` `7bd3cc1`. Not pushed, and no PR opened.

## Objective and authorized scope

The objective was to assess whether direct NBA feeds can replace the `shufinskiy/nba_data` cadence for V3 qualification and daily refresh. The four parts:
- the assessment itself;
- a crosswalk with an exposed-season rehearsal;
- a draft alternate registration;
- corroboration latency and admission semantics.

**Constraints.**
- No 2026–27 values were read.
- Requests were bounded and polite.
- No circumvention, and no recurring collection.
- No push, PR or issue edits.

**Mid-run instruction from the lead.** NBA's robots policy disallows Anthropic agents, so this agent made no further NBA requests beyond one `cdn.nba.com/robots.txt` check.

## Work completed

- [`docs/research/direct-capture-feasibility.md`](../research/direct-capture-feasibility.md): the verdict, terms, timing, limits, connectivity and cost, the crosswalk table, the latency estimate and proposed semantics, the request log and the approval list.
- [`docs/research/direct-capture-qualification-proposal.md`](../research/direct-capture-qualification-proposal.md): Stage D. It is marked DRAFT, NOT REGISTERED.
- `scripts/direct_capture_crosswalk.py`. It makes no network request, and has three subcommands:
  - `rehearse`: native V3 and box to archive form, compared with the archive and the player logs;
  - `shots`: the V3 legacy shot fields compared with `shotdetail`;
  - `finality`: the liveData edit lags.
- `tests/test_direct_capture_crosswalk.py`: 9 tests on synthetic fixtures.

## Key decisions and discoveries

- **Shufinskiy-dependent inputs.** Only `nbastatsv3`, `cdnnba` and `shotdetail`. The box logs and corroboration already come from Bill Mill and Bentes.
- **NBA access from this host, with an honest client (no browser headers).**
  - `stats.nba.com`: timed out on 3 of 3 requests.
  - `cdn.nba.com`: 403 on 5 of 5 requests, including robots.txt.
  - `www.nba.com` terms: 200.
  - The lead's audit found `www.nba.com/robots.txt` has `Disallow: /` for `anthropic-ai`, `ClaudeBot` and `Claude-Web`.
- **liveData is the binding constraint.**
  - No route reaches it, and Bill Mill documents an Akamai block even for browsers.
  - Without it, the frozen fallback plus D3 accepted about 86–87% of 2023–25 games, below R2's 97%.
- **The crosswalk is exact where bytes exist.**
  - **V3.** Bill Mill raw bundles reproduce the archive V3 rows: 1,530 of 1,530 on 3 exposed 2025–26 games.
  - **Box.** 61 of 61 player appearances match.
  - **Shots.** Deriving shots from V3 is inexact: `SHOT_DISTANCE` is `isqrt(x²+y²)//10` of the legacy coordinates, and there are 19 coordinate mismatches.
- **Finality.** liveData edits on 2025–26 ended within 2.04 h of each game's last action, in every game.
- **Latency.**
  - Bill Mill is complete by D+1 morning UTC and correction-stable after the 16:43 UTC full run on D+2.
  - Bentes is daily (observed 14:08 UTC), with assets replaced in place.
  - The proposal is `provisional` (not admitted) at D+1 and `qualified_daily` at D+2, after 17:00 UTC.
- **Cohort.** A cohort that is both disjoint from Stage R and archive-independent does not exist, because Stage R's cutoff is not yet known. The draft therefore offers Option E (disjoint, after `C_R`) and Option I (overlap justified by an ADR).
- **No ADR added.** The proposed decision text sits in the feasibility doc, to avoid an ADR number collision with parallel sessions.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | 633 passed, 3 skipped, including the 9 new tests |
| `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src` | All clean (403 files formatted; mypy: 85 source files, no issues) |
| `scripts/direct_capture_crosswalk.py rehearse` on 3 exposed 2025–26 bundles | V3 1,530 / 1,530 identical; player box 61 / 61, no field mismatches, at most 0.5 s minutes gap |
| `... shots` on the 2025–26 regular season | 219,158 matched; mismatches `LOC_X` 9, `LOC_Y` 10, `SHOT_DISTANCE` 115,572; derived distance matches 219,158 |
| `... finality` on 2025–26 `cdnnba` | Regular season: median 0.17 h, p90 1.48 h, max 2.04 h. Playoffs: max 1.79 h. |
| Independent review | Not run (the lead arranges it) |

## Network requests

- **NBA: 9 in total.** All but the permitted cdn robots.txt check were made before the lead's instruction.
- **Bill Mill host: 7.**
- **GitHub API: about 19, metadata and documentation only.**

The details are in the feasibility doc §5. Rehearsal bytes and reports are only in `/Volumes/Mini SSD/code/basketball-intelligence-lab/data/raw/direct-capture-rehearsal-2026-11-29/`, which is not committed.

## Blockers and remaining risks

- The maintainer's rights and robots decision, and a liveData route, are prerequisites for #219.
- The liveData crosswalk text forms (list joins and booleans) are Inferred from archive values and are unverified against native bytes.
- The Bentes daily inclusion lag is unverified without reading 2026–27 values.
- The Bill Mill mirror shares a publisher with C1, which weakens lineage independence.

## Next actions

1. Run an independent review of this branch's diff, then decide on push and PR.
2. Get maintainer answers to the eight approval items in the feasibility doc.
3. Consider adding the robots finding to `docs/data-sources.md`, coordinated with the parallel audit that captured the file.
4. Do not start #219 until Gate 0 of the draft passes.
