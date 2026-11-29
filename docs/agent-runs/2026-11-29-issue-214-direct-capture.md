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
- `tests/test_direct_capture_crosswalk.py`: 13 tests on synthetic fixtures after the review round.

## Key decisions and discoveries

- **Shufinskiy-dependent inputs.** Only `nbastatsv3`, `cdnnba` and `shotdetail`. The box logs and corroboration already come from Bill Mill and Bentes.
- **NBA access from this host, with an honest client (no browser headers).**
  - `stats.nba.com`: timed out on 3 of 3 requests.
  - `cdn.nba.com`: 403 on 4 of 4 requests, including robots.txt.
  - `www.nba.com` terms: 200.
  - The lead's audit found `www.nba.com/robots.txt` has `Disallow: /` for `anthropic-ai`, `ClaudeBot` and `Claude-Web`.
- **liveData is the binding constraint.**
  - No route reaches it, and Bill Mill documents an Akamai block even for browsers.
  - Without it, the frozen fallback plus D3 accepted about 86–87% of 2023–25 games, below R2's 97%.
- **The crosswalk is exact where bytes exist.**
  - **V3.** Bill Mill raw bundles reproduce the archive V3 rows on 3 exposed 2025–26 games: 1,608 rows each side, keyed on `actionId`, identical as exact text, with identical ordered lists. The first draft's 1,530 figure was wrong.
  - **Box.** 61 of 61 player appearances match.
  - **Shots.** Deriving shots from V3 is inexact: `SHOT_DISTANCE` is `isqrt(x²+y²)//10` of the legacy coordinates, and there are 19 coordinate mismatches.
- **Finality.** liveData edits on 2025–26 ended within 2.04 h of each game's last action, in every game. That is a lower bound on liveData edits only. No V3, box or stats correction window was measured.
- **Latency.**
  - **Bill Mill.** Inferred from its documentation, not measured: published by D+1 morning UTC and refetched on the D+1 and D+2 full runs. That it is stable against corrections after the D+2 run is an assumption.
  - **Bentes.** Daily (observed 14:08 UTC), with assets replaced in place. The inclusion lag is not measured.
  - **Proposal.**
    - `provisional` at D+1, from a preliminary capture: not admitted, counts and status only, at most T3.
    - `qualified_daily` on D+3 at about 14:10–17:00 UTC. It needs each game's finality capture (at least 48 h after its last action) and C1 and C2 versions later than that. Latency is about 57–60 h after the night's last game, and never under 48 h.
- **Cohort.** A cohort that is both disjoint from Stage R and archive-independent does not exist, because Stage R's cutoff is not yet known.
  - **Option E.** Disjoint, after `C_R`, and waiting for Stage R's run 9.
  - **Option I.** An explicit deviation from frozen r4 §3.3, needing approval as such, or else dropped.
- **Build path.** The frozen `build_pilot` and `check_build` accept only pinned Shufinskiy sources and `CONDITIONAL_YEARS = (2025,)`. A direct route therefore needs a registered non-frozen entry point, or a frozen-file change.
- **No ADR added.** The proposed decision text sits in the feasibility doc, to avoid an ADR number collision with parallel sessions.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` (round 1, `f49b683`) | 633 passed, 3 skipped |
| `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src` (round 1) | All clean |
| `uv run pytest -q` (round 2) | 637 passed, 3 skipped (13 crosswalk tests) |
| `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src` (round 2) | All checks passed; 403 files already formatted; mypy: no issues in 85 source files |
| `scripts/direct_capture_crosswalk.py rehearse` on 3 exposed 2025–26 bundles (round 2, offline re-run) | V3: 1,608 direct and 1,608 archive rows, 0 repeated `actionId` keys, 1,608 identical as text and numerically, ordered lists identical. Player box: 61 / 61, no field mismatches, at most 0.5 s minutes gap. Keyed on `actionNumber`: 78 repeated keys, 1,530 unique (the round-1 error). |
| `... shots` on the 2025–26 regular season (round 2, offline re-run) | 219,158 matched, 0 repeated keys; mismatches `LOC_X` 9, `LOC_Y` 10, `SHOT_DISTANCE` 115,572; derived distance matches 219,158 |
| `... finality` on 2025–26 `cdnnba` | Regular season: median 0.17 h, p90 1.48 h, max 2.04 h. Playoffs: max 1.79 h. |
| Independent review of `f49b683` | Run by the lead's reviewer: overall verdict accepted, 4 blockers and 11 nonblocking items. All addressed in round 2 (below). |

## Review round 2

| Finding | Fix |
| --- | --- |
| **B1.** `actionNumber` key collisions; 1,530 was false | `compare_rows` keys on `actionId`. It counts repeated keys, reports raw row counts on both sides and compares ordered lists. Exact-text equality is reported apart from numeric equality (N8). `compare_shots` counts repeats too. New tests cover shared `actionNumber` and text versus numeric equality. Re-run offline: 1,608 / 1,608. Every occurrence corrected. |
| **B2.** Option I misread r4 §3.3 | Option I is now described as an explicit deviation from §3.3, which covers any 2026–27 file. It lists the files and fields Stage D would read, and needs approval as a deviation reported with Stage R's result, or else it is dropped. |
| **B3.** The claim that the frozen build accepts direct-route inputs unchanged | Corrected and labelled Inferred. Feasibility §2.1 names the `load_snapshot` and `pinned_season` checks and the two code paths: a frozen `pilot_sources.py` change, or a registered non-frozen entry point with byte-for-byte equivalence. |
| **B4.** The two-day correction window was called documented | Relabelled Inferred: Bill Mill documents only a refetch policy, and no V3 or stats window was measured. The 48 h is now counted from the last action, not the game date. |
| **N1–N11** | 4 of 4 cdn 403s. "Tailscale exit node". Approval item 3 now says the mirror's bytes are obtained around nba.com's cloud-IP block with browser-like headers. The Option E cutoff mirrors `v3_r4_cohort.py`, and Option E waits for run 9. Provisional drops R8 (at most T3) and allows counts and status only. A changed admitted game is quarantined and withdrawn pending review. Gate 0 needs at least 30 games per feed, with liveData mandatory. New tests cover `compare_player_box` `only_box`/`only_logs` and the raw `load_bundle` branches. Request-log limits and client headers are stated. Lineage: Bill Mill C1 uses the same bundles, and CDN liveData shares an upstream with C2. Bentes lag is not measured. Robots timing (n01 came about 3 minutes after the parallel robots capture; check robots first). |

**Round 2 made no network requests.**

## Review round 3

The re-review of `5748cc8` closed B1–B4 and raised one blocker, fixed in a docs-only commit with no network requests:

- **B5.** `qualified_daily` contradicted the 48 h finality-capture rule.
  - Admission now requires every game's finality capture, a Bill Mill full-run version that started after the batch's latest finality capture, and a Bentes version updated after it.
  - Earliest admission is D+3, typically about 14:10–17:00 UTC at the observed update times.
  - Latency is about 57–60 h after the night's last game, about 60–63 h for its earlier games, and never under 48 h. Only provisional status meets #167's 24-hour target.
  - Every place that stated the timing is updated.
  - **One departure from the reviewer's suggested window.** I narrowed its "06:00–17:00 UTC": at 06:00 UTC on D+3 no Bill Mill full run has yet followed the finality capture.
- **N-a.** Option E: absent a recorded maintainer ranking, Stage D does not start.
- **N-b.** The Gate 0 spread is mechanical: at least 3 games per calendar month of the exposed regular season, with the lowest game IDs per month.

## Network requests

- **NBA: 9 in total.** All but the permitted cdn robots.txt check were made before the lead's instruction.
- **Bill Mill host: 7.**
- **GitHub API: about 19, metadata and documentation only.**

The details are in the feasibility doc §5. Rehearsal bytes and reports are only in `/Volumes/Mini SSD/code/basketball-intelligence-lab/data/raw/direct-capture-rehearsal-2026-11-29/`, which is not committed.

## Blockers and remaining risks

- The maintainer's rights and robots decision, and a liveData route, are prerequisites for #219.
- The liveData crosswalk text forms (list joins and booleans) are Inferred from archive values and are unverified against native bytes.
- The Bentes daily inclusion lag is not measured. Measuring it would mean reading 2026–27 values.
- The Bill Mill mirror shares a pipeline with C1 and the denominator, which weakens lineage independence.
- No NBA correction window for V3, box or stats has been measured. The 48 h capture rule is an assumption.
- The non-frozen build entry point does not exist yet. Its equivalence with the frozen build is unverified.
- **Process lesson.** Check a host's robots policy before the first request to it. n01 came about 3 minutes after the parallel audit had saved `www.nba.com/robots.txt`.

## Next actions

1. Run an independent review of this branch's diff, then decide on push and PR.
2. Get maintainer answers to the eight approval items in the feasibility doc.
3. Consider adding the robots finding to `docs/data-sources.md`, coordinated with the parallel audit that captured the file.
4. Do not start #219 until Gate 0 of the draft passes.
